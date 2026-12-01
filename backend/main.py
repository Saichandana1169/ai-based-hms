import math, os, secrets, hashlib, uuid, string, re
from datetime import datetime, timedelta, timezone
from bson import ObjectId
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPBearer
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel
from typing import Optional
import jwt, httpx, logging
log = logging.getLogger("uvicorn.error")
def _load_env():
    f = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(f):
        for ln in open(f, encoding="utf-8-sig"):
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1); os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
_load_env()

db = AsyncIOMotorClient(os.getenv("MONGO_URL", "mongodb://localhost:27017"))[os.getenv("DB_NAME", "hospital")]
SECRET = os.getenv("JWT_SECRET", "change-me")
UP = os.path.join(os.path.dirname(__file__), "uploads"); os.makedirs(UP, exist_ok=True)
app = FastAPI(title="Hospital AI")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS", "http://localhost:3000").split(","), allow_methods=["*"], allow_headers=["*"])
bearer = HTTPBearer()

DEPTS = ["General Medicine", "Cardiology", "Neurology", "Orthopedics", "Pediatrics", "Dermatology", "Gynecology", "ENT", "Ophthalmology", "Psychiatry"]
KW = {"Cardiology": "chest heart palpitation blood pressure breathless", "Neurology": "headache migraine seizure numb dizzy stroke memory",
      "Orthopedics": "bone joint fracture knee back pain shoulder sprain", "Pediatrics": "child baby infant toddler vaccination",
      "Dermatology": "skin rash itch acne eczema hair allergy", "Gynecology": "pregnan period menstrual pcos uterus",
      "ENT": "ear throat nose sinus tonsil hearing", "Ophthalmology": "eye vision blurry sight", "Psychiatry": "anxiety depress stress sleep panic mood"}
RATES = {"General": 1500, "Private": 4000, "ICU": 8000}  # default per-day bed charge by ward
rate_of = lambda b: b.get("rate") or RATES.get(b.get("ward"), 2000)
STAFF_ROLES = ["receptionist", "accountant", "pharmacist"]

# ---------- helpers ----------
def ser(d):
    if isinstance(d, list): return [ser(x) for x in d]
    if isinstance(d, dict): return {("id" if k == "_id" else k): ser(v) for k, v in d.items() if k not in ("password_hash", "temp_password")}
    if isinstance(d, ObjectId): return str(d)
    if isinstance(d, datetime): return d.isoformat()
    return d
def oid(s):
    try: return ObjectId(s)
    except Exception: raise HTTPException(400, "Invalid id")
def hp(p, salt=None):
    salt = salt or secrets.token_hex(8); return salt + "$" + hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 100000).hex()
def vp(p, h): return secrets.compare_digest(hp(p, h.split("$")[0]), h)
def tmp(): return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
now = lambda: datetime.now(timezone.utc).isoformat()

async def user(c=Depends(bearer)):
    try: return jwt.decode(c.credentials, SECRET, algorithms=["HS256"])
    except Exception: raise HTTPException(401, "Invalid or expired token")
def need(*roles):
    async def dep(u=Depends(user)):
        if u["role"] not in roles: raise HTTPException(403, "Not permitted for your role")
        return u
    return dep

async def assigned(did, pid):
    return await db.appointments.find_one({"doctor_id": did, "patient_id": pid, "status": {"$in": ["scheduled", "completed"]}}) is not None
async def can_read(u, pid):
    if u["role"] == "patient": return u["sub"] == pid
    if u["role"] == "doctor": return await assigned(u["sub"], pid)
    return u["role"] == "admin"

async def llm(system, prompt):
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not key:
        log.warning("AI: ANTHROPIC_API_KEY is not set - using built-in offline answers"); return None
    model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    try:
        async with httpx.AsyncClient(timeout=40) as c:
            r = await c.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                json={"model": model, "max_tokens": 600, "system": system, "messages": [{"role": "user", "content": prompt}]})
        d = r.json()
        if r.status_code != 200:
            log.error("AI: Anthropic API returned %s (model=%s): %s", r.status_code, model, (d.get("error") or {}).get("message", d)); return None
        return d["content"][0]["text"]
    except Exception as e:
        log.error("AI: could not reach Anthropic API: %s: %s", type(e).__name__, e); return None

async def triage(symptoms):
    t = await llm("You are a hospital triage assistant. Reply with ONLY one department name from: " + ", ".join(DEPTS), symptoms)
    if t:
        for d in DEPTS:
            if d.lower() in t.lower(): return d
    s = symptoms.lower(); best = max(KW, key=lambda d: sum(w in s for w in KW[d].split()))
    return best if any(w in s for w in KW[best].split()) else "General Medicine"

# ---------- seed ----------
@app.on_event("startup")
async def seed():
    if await db.users.find_one({"role": "admin"}): return
    await db.users.insert_one({"login_id": "admin", "name": "Hospital Admin", "role": "admin", "password_hash": hp("Admin@123")})
    names = ["Rajesh Kumar", "Anita Sharma", "Vikram Rao", "Meena Iyer", "Suresh Patel", "Kavita Nair", "Sunita Reddy", "Arjun Mehta", "Farhan Ali", "Lakshmi Menon",
             "Rohit Verma", "Priya Das", "Neha Singh", "Karthik B", "Divya Joshi"]
    for i, n in enumerate(names):
        pw = tmp()
        await db.users.insert_one({"login_id": f"DOC{i+1:03d}", "name": "Dr. " + n, "role": "doctor", "department": DEPTS[i % 10], "designation": "Senior Doctor" if i < 10 else "Junior Doctor",
            "days": [0, 1, 2, 3, 4, 5], "start": 9, "end": 17, "password_hash": hp(pw), "temp_password": pw})
    for r in STAFF_ROLES:
        await db.users.insert_one({"login_id": r, "name": r.title(), "role": r, "password_hash": hp(r.title() + "@123")})
    await db.beds.insert_many([{"number": f"{w}-{n}", "ward": w, "rate": RATES[w], "occupied": False} for w in ["General", "ICU", "Private"] for n in range(1, 8)])
    await db.inventory.insert_many([{"name": n, "qty": q, "reorder": 20, "unit": "units"} for n, q in [("Paracetamol 500mg", 300), ("Amoxicillin 250mg", 120), ("Insulin", 15), ("Saline 500ml", 80), ("Surgical Gloves", 10)]])

# ---------- auth ----------
class Login(BaseModel): login_id: str; password: str
class Reg(BaseModel): name: str; email: str; password: str; phone: str = ""; age: int = 0; gender: str = ""
def token(u): return jwt.encode({"sub": str(u["_id"]), "role": u["role"], "name": u["name"], "exp": datetime.now(timezone.utc) + timedelta(hours=8)}, SECRET, "HS256")

@app.post("/auth/login")
async def login(b: Login):
    lid = b.login_id.strip(); u = await db.users.find_one({"login_id": {"$in": [lid, lid.lower()]}})
    if not u or not vp(b.password, u["password_hash"]): raise HTTPException(401, "Wrong credentials")
    return {"token": token(u), "user": ser(u)}
@app.post("/auth/register")
async def register(b: Reg):
    lid = b.email.strip().lower(); b.name = b.name.strip(); b.phone = b.phone.strip()
    if not b.name: raise HTTPException(400, "Full name is required")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", lid): raise HTTPException(400, "Enter a valid email")
    if not re.fullmatch(r"\d{10}", b.phone): raise HTTPException(400, "Phone number must be exactly 10 digits")
    if not 1 <= b.age <= 120: raise HTTPException(400, "Enter a valid age (1-120)")
    if b.gender not in ("Male", "Female", "Other"): raise HTTPException(400, "Select gender")
    if await db.users.find_one({"login_id": lid}): raise HTTPException(400, "Email already registered")
    if len(b.password) < 8: raise HTTPException(400, "Password min 8 chars")
    d = {"login_id": lid, "name": b.name, "role": "patient", "phone": b.phone, "age": b.age, "gender": b.gender, "password_hash": hp(b.password), "created": now()}
    d["_id"] = (await db.users.insert_one(d)).inserted_id
    return {"token": token(d), "user": ser(d)}
class Pw(BaseModel): password: str
@app.post("/auth/change-password")
async def chpw(b: Pw, u=Depends(user)):
    if len(b.password) < 8: raise HTTPException(400, "Min 8 chars")
    await db.users.update_one({"_id": oid(u["sub"])}, {"$set": {"password_hash": hp(b.password)}, "$unset": {"temp_password": ""}}); return {"ok": True}

# ---------- AI ----------
class Msg(BaseModel): text: str
@app.post("/ai/triage")
async def ai_triage(b: Msg, u=Depends(need("patient", "admin"))): return {"department": await triage(b.text)}
RED = ("chest pain", "can't breathe", "cannot breathe", "difficulty breathing", "short of breath", "unconscious", "faint", "seizure", "stroke", "slurred", "paralys", "severe bleeding", "suicid", "overdose", "poison", "blood in vomit", "vomiting blood", "coughing blood", "worst headache")
TOPICS = [  # (keywords, title, self-care, see a doctor if)
    (("cold", "runny nose", "blocked nose", "stuffy", "sneez"), "common cold",
     ["Rest well and drink plenty of warm fluids (water, soups, herbal tea).", "Steam inhalation or saline nasal drops/gargles can ease a blocked nose and sore throat.", "Honey with warm water or ginger tea can soothe the throat and cough (not for children under 1 year).", "Wash hands often, cover your mouth when coughing, and avoid smoke, dust and cold drinks."],
     ["the cold lasts more than 10 days or keeps coming back (it may be sinusitis, allergy or another infection)", "you have fever above 38.5 C (101 F) for more than 3 days, facial pain or thick green/yellow discharge", "you have wheezing, breathlessness or chest tightness"]),
    (("fever", "temperature", "chills"), "fever",
     ["Rest, drink plenty of fluids and wear light clothing.", "Paracetamol can be taken at the dose on the label or as your doctor advised; do not exceed the daily limit.", "Sponge with lukewarm water if you feel very hot."],
     ["fever lasts more than 3 days or goes above 39.5 C (103 F)", "you have rash, severe headache, stiff neck, confusion, or pain while passing urine", "the patient is an infant, elderly, pregnant or has a long-term illness"]),
    (("cough",), "cough",
     ["Drink warm fluids, take honey with warm water, and avoid smoke, dust and cold drinks.", "Steam inhalation may help; keep your head slightly raised while sleeping."],
     ["cough lasts more than 2 weeks, or you cough up blood", "you have breathlessness, wheezing, chest pain or high fever", "you have weight loss or night sweats"]),
    (("sore throat", "throat pain", "throat"), "sore throat",
     ["Gargle with warm salt water several times a day and sip warm fluids.", "Rest your voice and avoid very cold, spicy or oily food."],
     ["pain is severe, you cannot swallow, or it lasts more than a week", "you have high fever or white patches on the tonsils"]),
    (("headache", "migraine", "head ache"), "headache",
     ["Rest in a quiet, dark room, drink water and do not skip meals.", "Reduce screen time, manage stress and keep a regular sleep routine.", "Avoid frequent painkillers; they can worsen headaches."],
     ["it is sudden and severe, or the worst headache of your life", "you have weakness, vision problems, confusion, fever with stiff neck, or it follows a head injury", "headaches are getting more frequent or do not respond to rest"]),
    (("stomach", "vomit", "nausea", "diarrh", "loose motion", "gastric", "acidity", "indigestion"), "stomach upset",
     ["Sip oral rehydration solution (ORS), water, coconut water or rice water often.", "Eat light food (rice, banana, toast, curd) and avoid oily, spicy food, tea/coffee and alcohol.", "Wash hands and eat freshly cooked food."],
     ["you cannot keep fluids down, or feel very weak, dizzy or have very little urine", "there is blood in stool or vomit, severe pain, or fever", "symptoms last more than 2 days (sooner for children and elderly)"]),
    (("body pain", "body ache", "muscle", "back pain", "joint", "knee", "neck pain"), "body or joint pain",
     ["Rest the area, avoid heavy lifting, and apply a warm compress (or cold pack for a fresh injury).", "Gentle stretching and good posture help."],
     ["pain follows an injury, swelling or you cannot move the limb", "pain spreads with numbness or weakness, or lasts more than a week"]),
    (("rash", "itch", "skin", "allerg", "hives"), "skin problem or allergy",
     ["Avoid scratching, keep the area clean and dry, and avoid the suspected trigger (new soap, food, medicine).", "Wear loose cotton clothes."],
     ["there is swelling of the lips or face, or breathing difficulty (emergency)", "the rash spreads quickly, blisters, or comes with fever", "it lasts more than a few days"]),
    (("sleep", "insomnia", "stress", "anxiety", "depress", "panic", "tension"), "sleep or stress problem",
     ["Keep fixed sleep and wake times, avoid caffeine and screens late at night, and exercise regularly.", "Try slow breathing, short walks, and talking to someone you trust."],
     ["the problem lasts more than 2 weeks or affects work and daily life", "you feel hopeless or have thoughts of harming yourself (seek help immediately)"]),
    (("sugar", "diabet"), "blood sugar concern",
     ["Follow your meal plan, limit sweets and refined carbohydrates, walk daily and take medicines as prescribed."],
     ["you have excessive thirst, frequent urination, blurred vision, or sugar readings are very high or very low"]),
    (("blood pressure", "hypertension", " bp"), "blood pressure concern",
     ["Reduce salt, avoid smoking, limit alcohol, exercise regularly and check blood pressure at home."],
     ["you have severe headache, chest pain, breathlessness or readings above 180/120"]),
]
def offline_chat(text, dept):
    t = " " + text.lower() + " "
    if any(r in t for r in RED):
        return "This may be an emergency. Please go to the nearest hospital emergency department or call your local emergency number right now. Do not wait for an appointment."
    hit = [x for x in TOPICS if any(k in t for k in x[0])][:2]
    if not hit:
        return f"I can give general health information, but I could not match your question to a common problem. Please describe your main symptom and how long you have had it (for example: 'sore throat for 3 days').\n\nA suitable department for you would be {dept}. You can request an appointment from the Appointments page. For severe symptoms, seek emergency care."
    out = []
    for kws, title, care, see in hit:
        out.append(f"About your {title}:\n" + "\n".join("- " + c for c in care) + "\n\nSee a doctor if:\n" + "\n".join("- " + c for c in see))
    m = re.search(r"(\d+)\s*(day|week|month)", t)
    long_ = bool(m and ((m.group(2) == "day" and int(m.group(1)) >= 10) or m.group(2) != "day" and int(m.group(1)) >= 2 or m.group(2) == "month")) or bool(re.search(r"\b(weeks|months)\b", t))
    head = "Since this has lasted a long time (about 10 days or more), it is best to get examined by a doctor rather than only treating it at home.\n\n" if long_ else ""
    return head + "\n\n".join(out) + f"\n\nSuggested department: {dept}. You can request an appointment from the Appointments page.\n\nThis is general information, not a diagnosis. Seek emergency care for severe symptoms."
@app.post("/ai/chat")
async def ai_chat(b: Msg, u=Depends(user)):
    a = await llm("You are a hospital health-information assistant. Give general, safe information, never diagnose, advise seeing a doctor and emergency care for red flags. Be concise.", b.text)
    return {"reply": a or offline_chat(b.text, await triage(b.text))}
# ---- AI patient summary (same text for patient, doctor and admin; stored per patient, regenerated only when the record changes) ----
FIXES = {r"re-?o+c+u?r+e?n+c?e": "recurrence", r"\bmigrane\b": "migraine", r"\bhead ?ache\b": "headache", r"\bdiabeties\b": "diabetes", r"\bhypertention\b": "hypertension"}
MEDS = {"dolo": "paracetamol", "crocin": "paracetamol", "calpol": "paracetamol", "paracetamol": "paracetamol", "ibuprofen": "ibuprofen", "brufen": "ibuprofen",
        "metformin": "metformin", "amlodipine": "amlodipine", "azithromycin": "azithromycin", "amoxicillin": "amoxicillin", "cetirizine": "cetirizine", "pantoprazole": "pantoprazole"}
CONDS = [  # (keywords, label, precautions)
    (("migraine", "headache"), "migraine / headache", [
        "Note and avoid personal triggers such as skipped meals, poor sleep, stress, bright light, strong smells and too much screen time.",
        "Keep a regular sleep routine, eat on time and drink enough water through the day.",
        "At the first sign of an attack, rest in a quiet, dark room and take the medicine exactly as prescribed.",
        "Keep a headache diary (date, duration, triggers) and show it at follow-up visits.",
        "Do not overuse painkillers; frequent use can make headaches worse.",
        "Seek urgent care for a sudden severe headache, weakness or numbness, difficulty speaking, loss of vision, confusion, or headache with fever and stiff neck."]),
    (("diabet", "sugar"), "diabetes", [
        "Check blood sugar as advised, follow the meal plan, limit sweets and refined carbohydrates, and stay physically active.",
        "Look after your feet and seek care for low-sugar symptoms (sweating, shakiness, confusion) or very high readings."]),
    (("hypertension", "blood pressure", " bp"), "high blood pressure", [
        "Reduce salt, avoid smoking and limit alcohol, exercise regularly and check blood pressure at home.",
        "Seek urgent care for chest pain, severe headache or breathlessness."]),
    (("asthma", "wheez"), "asthma", [
        "Keep the inhaler with you, avoid dust, smoke and known triggers, and seek urgent help if breathing becomes difficult."]),
    (("fever", "infection", "typhoid", "dengue", "viral"), "fever / infection", [
        "Rest, drink plenty of fluids, and complete any prescribed course of medicines.",
        "Seek care if fever lasts more than 3 days, is very high, or comes with rash, bleeding, severe weakness or confusion."]),
    (("fracture", "sprain", "joint", "back pain", "knee"), "bone / joint problem", [
        "Rest the affected area, avoid heavy lifting or sudden movements, and follow physiotherapy advice."]),
    (("anemia", "anaemia"), "anaemia", [
        "Eat iron-rich foods (greens, pulses, dates, jaggery) and take supplements only as prescribed."]),
    (("thyroid",), "thyroid problem", [
        "Take thyroid medicine on an empty stomach at the same time daily and keep regular blood tests."]),
    (("allerg", "rash", "eczema"), "allergy / skin problem", [
        "Avoid known allergens and irritants, and stop any new medicine or product that triggers a reaction and tell your doctor."]),
]
MED_TIPS = {"paracetamol": "Paracetamol: do not exceed the prescribed dose, avoid taking other products that also contain paracetamol, and avoid alcohol.",
            "ibuprofen": "Ibuprofen: take with food and avoid it if you have stomach ulcers, kidney problems or asthma unless your doctor says it is safe."}

def _fix(t):
    t = " ".join(str(t).split())
    for k, v in FIXES.items(): t = re.sub(k, v, t, flags=re.I)
    return t
def _sent(t): t = _fix(t); return t[:1].upper() + t[1:]
def _drug(t):
    t = _fix(t); low = t.lower()
    for k, g in MEDS.items():
        if k in low:
            name = re.sub(r"\b(dolo)\b", "Dolo", t, flags=re.I); name = name[:1].upper() + name[1:]
            return f"{name} ({g}{' 650 mg' if 'dolo' in low and '650' in low else ''})" if g.lower() not in low else name
    return t[:1].upper() + t[1:]
def _d(s):
    try: return datetime.fromisoformat(s).strftime("%d %b %Y")
    except Exception: return ""
def _join(a):
    a = [x for x in a if x]
    return a[0] if len(a) == 1 else ", ".join(a[:-1]) + " and " + a[-1] if a else ""

def build_summary(p, c, notes):
    g = lambda k: [e for e in (c.get(k) or []) if e.get("text", "").strip()]
    name, age, sex = p.get("name", "The patient"), p.get("age"), (p.get("gender") or "").lower()
    who = f"{name}, {age}-year-old {sex}".replace("  ", " ").rstrip() if age else f"{name}{', ' + sex if sex else ''}"
    dg, hs, rx, lb = g("diagnoses"), g("history"), g("prescriptions"), g("labs")
    out = ["Summary:", f"- Patient: {who}."]
    if dg:
        e = dg[-1]; out.append("- Diagnosis: " + _join([_sent(x["text"]) for x in dg]) + f". (Recorded by {e.get('by', 'the doctor')} on {_d(e.get('at'))}.)")
    else: out.append("- Diagnosis: none recorded yet.")
    if hs:
        parts = []
        for x in hs:
            t = _fix(x["text"]); t = "a " + t if re.match(r"few\b", t, re.I) else t; parts.append(f"an earlier episode was reported {t}" if re.search(r"\bago\b|\blast (week|month|year)\b", t, re.I) else _sent(t))
        out.append("- Medical history: " + "; ".join(parts) + ".")
    else: out.append("- Medical history: none recorded yet.")
    out.append("- Medicines prescribed: " + (_join([_drug(x["text"]) for x in rx]) + "." if rx else "none recorded yet."))
    out.append("- Laboratory results: " + ("; ".join(_sent(x["text"]) for x in lb) + "." if lb else "no results recorded yet."))
    if notes:
        n = notes[0]; bits = [f"{k}: {n[f]}" for k, f in (("medicines", "medicines"), ("improvement", "improvement"), ("treatment", "treatment"), ("next appointment", "next_appointment")) if n.get(f)]
        if bits: out.append("- Latest follow-up (" + n.get("by", "doctor") + ", " + _d(n.get("at")) + "): " + "; ".join(bits) + ".")
    text = _fix(" ".join([x["text"] for k in ("diagnoses", "history") for x in g(k)])).lower()
    out += ["", "Precautions and self-care:"]
    tips, seen = [], False
    for kws, label, pr in CONDS:
        if any(k in text for k in kws): tips += pr; seen = True
    if not seen: tips.append("Follow your doctor's advice about the recorded condition and report any new or worsening symptoms early." if dg else "Once your doctor records a diagnosis, this section will list precautions specific to it; meanwhile report any new or worsening symptoms early.")
    low_rx = " ".join(x["text"] for x in rx).lower()
    for k, g_ in MEDS.items():
        if k in low_rx and g_ in MED_TIPS and MED_TIPS[g_] not in tips: tips.append(MED_TIPS[g_])
    tips += ["Take medicines exactly as prescribed and do not stop or change them without asking your doctor.", "Keep your follow-up appointments and carry your reports to every visit."]
    out += ["- " + t for t in tips]
    out += ["", "Note: AI-generated from the recorded details for information only. It is not a diagnosis; please follow your doctor's advice and seek emergency care if you feel seriously unwell."]
    return "\n".join(out)

async def patient_summary(pid):
    p = await db.users.find_one({"_id": oid(pid)}) or {}
    c = await db.clinical.find_one({"patient_id": pid}) or {}
    notes = [n async for n in db.notes.find({"patient_id": pid}).sort("at", -1)]
    facts = ser({"patient": {k: p.get(k) for k in ("name", "age", "gender")}, "clinical": {k: c.get(k, []) for k in ("history", "diagnoses", "prescriptions", "labs")}, "notes": notes})
    fp = hashlib.sha256(str(facts).encode()).hexdigest()
    cached = await db.ai_summaries.find_one({"patient_id": pid})
    if cached and cached.get("fp") == fp and cached.get("source") == ("ai" if os.getenv("ANTHROPIC_API_KEY") else "rules"): return cached["summary"]
    text = None
    if os.getenv("ANTHROPIC_API_KEY"):
        text = await llm("You write a short patient summary for a hospital record, read by both the patient and the doctor. Use ONLY the facts given; never invent facts. Fix obvious spelling mistakes and write correct, clear medical wording (e.g. 'reoccurence' -> 'recurrence'). Plain text only, no markdown symbols other than '- ' bullets. Use exactly two sections titled 'Summary:' and 'Precautions and self-care:' (4-6 short bullets of safe, general precautions for the recorded condition and medicines), then a final one-line 'Note:' that this is AI-generated information, not a diagnosis.", str(facts))
    src = "ai" if text else "rules"
    text = text or build_summary(ser(p), ser(c), ser(notes))
    await db.ai_summaries.update_one({"patient_id": pid}, {"$set": {"fp": fp, "summary": text, "source": src, "at": now()}}, upsert=True)
    return text

@app.get("/ai/summary/{pid}")
async def ai_summary(pid: str, u=Depends(need("doctor", "admin", "patient"))):
    if not await can_read(u, pid): raise HTTPException(403, "Access denied")
    return {"summary": await patient_summary(pid)}

# ---------- departments / doctors ----------
class NewDoc(BaseModel): name: str; department: str; designation: str = "Junior Doctor"
def cred(d): return {**ser(d), "login_id": d["login_id"], "temp_password": d.get("temp_password", "(changed by user)")}
@app.get("/departments")
async def depts(u=Depends(user)): return DEPTS
@app.get("/doctors")
async def doctors(u=Depends(need("admin"))): return [cred(d) async for d in db.users.find({"role": "doctor"})]
@app.post("/doctors")
async def add_doc(b: NewDoc, u=Depends(need("admin"))):
    if b.department not in DEPTS or not b.name.strip(): raise HTTPException(400, "Doctor name and department are required")
    n = await db.users.count_documents({"role": "doctor"}); pw = tmp()
    while await db.users.find_one({"login_id": f"DOC{n+1:03d}"}): n += 1
    d = {"login_id": f"DOC{n+1:03d}", "name": b.name, "role": "doctor", "department": b.department, "designation": b.designation, "days": [0, 1, 2, 3, 4, 5], "start": 9, "end": 17, "password_hash": hp(pw), "temp_password": pw}
    d["_id"] = (await db.users.insert_one(d)).inserted_id; return cred(d)
class DocEdit(BaseModel): department: Optional[str] = None; designation: Optional[str] = None; name: Optional[str] = None
@app.put("/doctors/{id}")
async def edit_doc(id: str, b: DocEdit, u=Depends(need("admin"))):
    s = {k: v for k, v in b.dict().items() if v}
    if s: await db.users.update_one({"_id": oid(id), "role": "doctor"}, {"$set": s})
    return {"ok": True}
@app.post("/users/{id}/reset-password")
async def reset(id: str, u=Depends(need("admin"))):
    pw = tmp(); r = await db.users.update_one({"_id": oid(id), "role": {"$in": ["doctor"] + STAFF_ROLES}}, {"$set": {"password_hash": hp(pw), "temp_password": pw}})
    if not r.matched_count: raise HTTPException(404, "User not found")
    return {"temp_password": pw}

async def free(d, date):
    try: wd = datetime.strptime(date, "%Y-%m-%d").weekday()
    except ValueError: raise HTTPException(400, "Date must be YYYY-MM-DD")
    if wd not in d.get("days", []): return []
    taken = {a["time"] async for a in db.appointments.find({"doctor_id": str(d["_id"]), "date": date, "status": "scheduled"})}
    return [f"{h:02d}:{m}" for h in range(d.get("start", 9), d.get("end", 17)) for m in ("00", "30") if f"{h:02d}:{m}" not in taken]
@app.get("/availability")
async def avail(department: str, date: str, u=Depends(need("admin"))):
    return [{"id": str(d["_id"]), "name": d["name"], "designation": d["designation"], "free": await free(d, date)} async for d in db.users.find({"role": "doctor", "department": department})]

# ---------- appointments ----------
class Req(BaseModel): symptoms: str; department: Optional[str] = None
@app.post("/appointments")
async def request_appt(b: Req, u=Depends(need("patient"))):
    if not b.symptoms.strip(): raise HTTPException(400, "Please describe your symptoms")
    ai = await triage(b.symptoms); dep = b.department if b.department in DEPTS else ai
    d = {"patient_id": u["sub"], "patient_name": u["name"], "symptoms": b.symptoms, "ai_department": ai, "department": dep, "status": "requested", "created": now()}
    d["_id"] = (await db.appointments.insert_one(d)).inserted_id; return ser(d)
@app.get("/appointments")
async def appts(u=Depends(need("patient", "doctor", "admin"))):
    q = {"admin": {}, "patient": {"patient_id": u["sub"]}, "doctor": {"doctor_id": u["sub"], "status": {"$in": ["scheduled", "completed"]}}}[u["role"]]
    return ser([a async for a in db.appointments.find(q).sort("created", -1)])
class Sched(BaseModel): doctor_id: str; date: str; time: str; department: Optional[str] = None
@app.put("/appointments/{id}/schedule")
async def schedule(id: str, b: Sched, u=Depends(need("admin"))):
    a = await db.appointments.find_one({"_id": oid(id)}); d = await db.users.find_one({"_id": oid(b.doctor_id), "role": "doctor"})
    if not a or not d: raise HTTPException(404, "Not found")
    dep = b.department or a["department"]
    if d["department"] != dep: raise HTTPException(400, "Doctor is not in this department")
    if b.time not in await free(d, b.date): raise HTTPException(409, "Doctor not available at that date/time")
    await db.appointments.update_one({"_id": a["_id"]}, {"$set": {"department": dep, "doctor_id": b.doctor_id, "doctor_name": d["name"], "date": b.date, "time": b.time, "status": "scheduled"}}); return {"ok": True}
class St(BaseModel): status: str
@app.put("/appointments/{id}/status")
async def set_status(id: str, b: St, u=Depends(need("doctor", "admin"))):
    if b.status not in ("completed", "cancelled"): raise HTTPException(400, "Bad status")
    q = {"_id": oid(id)}
    if u["role"] == "doctor": q["doctor_id"] = u["sub"]
    r = await db.appointments.update_one(q, {"$set": {"status": b.status}})
    if not r.matched_count: raise HTTPException(404, "Not found")
    return {"ok": True}

# ---------- patients / clinical ----------
@app.get("/patients")
async def patients(u=Depends(need("admin", "doctor", "receptionist", "accountant"))):
    q = {"role": "patient"}
    if u["role"] == "doctor":
        ids = await db.appointments.distinct("patient_id", {"doctor_id": u["sub"], "status": {"$in": ["scheduled", "completed"]}}); q["_id"] = {"$in": [ObjectId(i) for i in ids]}
    return ser([p async for p in db.users.find(q, {"name": 1, "phone": 1, "age": 1, "gender": 1, "login_id": 1})])
@app.get("/patients/{pid}")
async def profile(pid: str, u=Depends(user)):
    if not await can_read(u, pid): raise HTTPException(403, "Access denied")
    p = await db.users.find_one({"_id": oid(pid)}); c = await db.clinical.find_one({"patient_id": pid}) or {}
    return ser({"patient": p, "clinical": {k: c.get(k, []) for k in ("history", "diagnoses", "prescriptions", "labs")},
        "notes": [n async for n in db.notes.find({"patient_id": pid}).sort("at", -1)], "reports": [r async for r in db.reports.find({"patient_id": pid}, {"path": 0})],
        "admissions": [a async for a in db.admissions.find({"patient_id": pid})], "appointments": [a async for a in db.appointments.find({"patient_id": pid})]})
class Entry(BaseModel): kind: str; text: str
@app.post("/patients/{pid}/clinical")
async def add_clin(pid: str, b: Entry, u=Depends(need("doctor"))):
    if not await assigned(u["sub"], pid): raise HTTPException(403, "Not your patient")
    if b.kind not in ("history", "diagnoses", "prescriptions", "labs"): raise HTTPException(400, "Bad kind")
    await db.clinical.update_one({"patient_id": pid}, {"$push": {b.kind: {"text": b.text, "by": u["name"], "at": now()}}}, upsert=True); return {"ok": True}
class Note(BaseModel): medicines: str = ""; improvement: str = ""; treatment: str = ""; next_appointment: str = ""
@app.post("/patients/{pid}/notes")
async def add_note(pid: str, b: Note, u=Depends(need("doctor"))):
    if not await assigned(u["sub"], pid): raise HTTPException(403, "Not your patient")
    await db.notes.insert_one({**b.dict(), "patient_id": pid, "by": u["name"], "at": now()}); return {"ok": True}
@app.post("/patients/{pid}/reports")
async def upload(pid: str, title: str = Form(...), file: UploadFile = File(...), u=Depends(need("doctor", "patient", "admin"))):
    if not await can_read(u, pid): raise HTTPException(403, "Access denied")
    data = await file.read()
    if len(data) > 10_000_000: raise HTTPException(413, "Max 10MB")
    fn = f"{uuid.uuid4().hex}_{re.sub(r'[^A-Za-z0-9._-]', '_', file.filename or 'file')}"
    open(os.path.join(UP, fn), "wb").write(data)
    await db.reports.insert_one({"patient_id": pid, "title": title, "filename": file.filename, "path": fn, "by": u["name"], "at": now()}); return {"ok": True}
@app.get("/reports/{id}/download")
async def download(id: str, u=Depends(user)):
    r = await db.reports.find_one({"_id": oid(id)})
    if not r or not await can_read(u, r["patient_id"]): raise HTTPException(403, "Access denied")
    return FileResponse(os.path.join(UP, r["path"]), filename=r["filename"])

# ---------- admissions / beds ----------
@app.get("/beds")
async def beds(u=Depends(need("admin", "receptionist"))): return ser([{**b, "rate": rate_of(b)} async for b in db.beds.find()])
class Bed(BaseModel): number: str; ward: str; rate: Optional[float] = None
@app.post("/beds")
async def add_bed(b: Bed, u=Depends(need("admin"))):
    if not b.number.strip() or not b.ward.strip(): raise HTTPException(400, "Bed number and ward are required")
    if b.rate is not None and b.rate <= 0: raise HTTPException(400, "Rate must be positive")
    await db.beds.insert_one({**b.dict(), "rate": b.rate or RATES.get(b.ward.strip(), 2000), "occupied": False}); return {"ok": True}
class Adm(BaseModel): patient_id: str; bed_id: str; reason: str
@app.get("/admissions")
async def adms(u=Depends(need("admin", "receptionist"))): return ser([a async for a in db.admissions.find({}, {"discharge_summary": 0, "amount": 0}).sort("at", -1)])
@app.post("/admissions")
async def admit(b: Adm, u=Depends(need("admin", "receptionist"))):
    p = await db.users.find_one({"_id": oid(b.patient_id), "role": "patient"}); bed = await db.beds.find_one({"_id": oid(b.bed_id), "occupied": False})
    if not b.reason.strip(): raise HTTPException(400, "Reason for admission is required")
    if not p or not bed: raise HTTPException(400, "Invalid patient or bed not free")
    await db.beds.update_one({"_id": bed["_id"]}, {"$set": {"occupied": True}})
    await db.admissions.insert_one({"patient_id": b.patient_id, "patient_name": p["name"], "bed_id": b.bed_id, "bed": bed["number"], "rate": rate_of(bed), "reason": b.reason.strip(), "status": "admitted", "at": now()}); return {"ok": True}
async def discharge_summary(a, days):
    pid = a["patient_id"]; c = await db.clinical.find_one({"patient_id": pid}) or {}
    notes = [n async for n in db.notes.find({"patient_id": pid}).sort("at", -1).limit(3)]
    g = lambda k: "; ".join(e["text"] for e in c.get(k, [])) or "not recorded"
    nt = " | ".join(f"medicines={n.get('medicines') or '-'}, treatment={n.get('treatment') or '-'}, improvement={n.get('improvement') or '-'}, next visit={n.get('next_appointment') or '-'}" for n in notes) or "none"
    facts = f"Patient: {a['patient_name']}. Admitted {a['at'][:10]} to bed {a['bed']} for: {a['reason']}. Stay: {days} day(s). Diagnoses: {g('diagnoses')}. Prescriptions: {g('prescriptions')}. Lab results: {g('labs')}. History: {g('history')}. Recent follow-up notes: {nt}."
    ai = await llm("Write a clear, kind discharge summary for the PATIENT in plain language (no jargon) with short sections: Why you were admitted, Treatment you received, Medicines, Care at home, When to seek urgent help, Follow-up. Use ONLY the facts given; never invent details; write 'please ask your doctor' where information is missing.", facts)
    return ai or (f"Discharge summary for {a['patient_name']}\n\nWhy you were admitted: {a['reason']} (bed {a['bed']}, {days} day(s)).\nDiagnoses: {g('diagnoses')}.\nMedicines: {g('prescriptions')}.\nLab results: {g('labs')}.\nLatest follow-up: {nt}.\n\nCare at home: take medicines as prescribed, rest, and keep your follow-up appointment.\nSeek urgent care if symptoms worsen, you have high fever, chest pain, breathing trouble or severe pain.\nFor anything unclear, please ask your doctor.")
@app.put("/admissions/{id}/discharge")
async def discharge(id: str, u=Depends(need("admin", "receptionist"))):
    a = await db.admissions.find_one({"_id": oid(id), "status": "admitted"})
    if not a: raise HTTPException(404, "Not found")
    bed = await db.beds.find_one({"_id": oid(a["bed_id"])}) or {}
    rate = a.get("rate") or rate_of(bed); end = datetime.now(timezone.utc)
    days = max(1, math.ceil((end - datetime.fromisoformat(a["at"])).total_seconds() / 86400)); amount = days * rate
    summary = await discharge_summary(a, days)
    await db.admissions.update_one({"_id": a["_id"]}, {"$set": {"status": "discharged", "discharged_at": end.isoformat(), "days": days, "rate": rate, "amount": amount, "discharge_summary": summary}})
    await db.beds.update_one({"_id": oid(a["bed_id"])}, {"$set": {"occupied": False}})
    await db.bills.insert_one({"patient_id": a["patient_id"], "patient_name": a["patient_name"], "description": f"Bed charges - {a['bed']}: {days} day(s) x {rate:g} per day", "amount": amount, "days": days, "rate": rate, "admission_id": id, "paid": False, "at": end.isoformat()})
    return {"ok": True, "days": days}

# ---------- billing ----------
class Bill(BaseModel): patient_id: str; description: str; amount: float
@app.get("/bills")
async def bills(u=Depends(need("admin", "accountant", "patient"))):
    return ser([b async for b in db.bills.find({"patient_id": u["sub"]} if u["role"] == "patient" else {}).sort("at", -1)])
@app.post("/bills")
async def add_bill(b: Bill, u=Depends(need("admin", "accountant"))):
    p = await db.users.find_one({"_id": oid(b.patient_id), "role": "patient"})
    if not p: raise HTTPException(404, "Patient not found")
    if not b.description.strip() or b.amount <= 0: raise HTTPException(400, "Description and a positive amount are required")
    await db.bills.insert_one({**b.dict(), "patient_name": p["name"], "paid": False, "at": now()}); return {"ok": True}
@app.put("/bills/{id}/pay")
async def pay(id: str, u=Depends(need("admin", "accountant"))): await db.bills.update_one({"_id": oid(id)}, {"$set": {"paid": True}}); return {"ok": True}

# ---------- inventory ----------
class Item(BaseModel): name: str; qty: int; reorder: int = 20
@app.get("/inventory")
async def inv(u=Depends(need("admin", "pharmacist"))): return ser([i async for i in db.inventory.find()])
@app.post("/inventory")
async def add_item(b: Item, u=Depends(need("admin", "pharmacist"))):
    if not b.name.strip() or b.qty < 0: raise HTTPException(400, "Item name and a valid quantity are required")
    await db.inventory.insert_one({**b.dict(), "unit": "units"}); return {"ok": True}
class Qty(BaseModel): qty: int
@app.put("/inventory/{id}")
async def set_qty(id: str, b: Qty, u=Depends(need("admin", "pharmacist"))): await db.inventory.update_one({"_id": oid(id)}, {"$set": {"qty": b.qty}}); return {"ok": True}

# ---------- staff / analytics ----------
class NewStaff(BaseModel): name: str; role: str
@app.get("/staff")
async def staff(u=Depends(need("admin"))): return [cred(s) async for s in db.users.find({"role": {"$in": STAFF_ROLES}})]
@app.post("/staff")
async def add_staff(b: NewStaff, u=Depends(need("admin"))):
    if b.role not in STAFF_ROLES or not b.name.strip(): raise HTTPException(400, "Name and role are required")
    pw = tmp(); lid = f"{b.role[:3].upper()}{await db.users.count_documents({'role': b.role}) + 1:03d}"
    d = {"login_id": lid, "name": b.name, "role": b.role, "password_hash": hp(pw), "temp_password": pw}; d["_id"] = (await db.users.insert_one(d)).inserted_id; return cred(d)
@app.get("/analytics")
async def analytics(u=Depends(need("admin"))):
    c = lambda col, q={}: db[col].count_documents(q)
    bills = [b async for b in db.bills.find()]
    return {"patients": await c("users", {"role": "patient"}), "doctors": await c("users", {"role": "doctor"}), "appointments_requested": await c("appointments", {"status": "requested"}),
        "appointments_scheduled": await c("appointments", {"status": "scheduled"}), "appointments_completed": await c("appointments", {"status": "completed"}),
        "beds_total": await c("beds"), "beds_occupied": await c("beds", {"occupied": True}), "admitted_now": await c("admissions", {"status": "admitted"}),
        "revenue_paid": sum(b["amount"] for b in bills if b["paid"]), "revenue_pending": sum(b["amount"] for b in bills if not b["paid"]),
        "low_stock": await c("inventory", {"$expr": {"$lte": ["$qty", "$reorder"]}})}

# ---------- removals (admin) ----------
async def _remove_user(id, roles):
    u = await db.users.find_one({"_id": oid(id), "role": {"$in": roles}})
    if not u: raise HTTPException(404, "Account not found")
    await db.users.delete_one({"_id": u["_id"]}); return u
@app.delete("/doctors/{id}")
async def del_doc(id: str, u=Depends(need("admin"))):
    d = await _remove_user(id, ["doctor"])
    # future/booked appointments go back to the queue so admin can reassign another doctor
    r = await db.appointments.update_many({"doctor_id": id, "status": "scheduled"}, {"$set": {"status": "requested"}, "$unset": {"doctor_id": "", "doctor_name": "", "date": "", "time": ""}})
    return {"ok": True, "appointments_returned_to_queue": r.modified_count}
@app.delete("/staff/{id}")
async def del_staff(id: str, u=Depends(need("admin"))): await _remove_user(id, STAFF_ROLES); return {"ok": True}
@app.delete("/inventory/{id}")
async def del_item(id: str, u=Depends(need("admin", "pharmacist"))): await db.inventory.delete_one({"_id": oid(id)}); return {"ok": True}
@app.delete("/beds/{id}")
async def del_bed(id: str, u=Depends(need("admin"))):
    b = await db.beds.find_one({"_id": oid(id)})
    if not b: raise HTTPException(404, "Bed not found")
    if b.get("occupied"): raise HTTPException(400, "Bed is occupied; discharge the patient first")
    await db.beds.delete_one({"_id": b["_id"]}); return {"ok": True}
@app.delete("/bills/{id}")
async def del_bill(id: str, u=Depends(need("admin"))): await db.bills.delete_one({"_id": oid(id)}); return {"ok": True}
@app.delete("/appointments/{id}")
async def del_appt(id: str, u=Depends(need("admin"))): await db.appointments.delete_one({"_id": oid(id)}); return {"ok": True}

# ---------- edit / delete clinical entries & follow-up notes (assigned doctor only) ----------
class EditText(BaseModel): text: str
async def _own(u, pid, kind=None):
    if not await assigned(u["sub"], pid): raise HTTPException(403, "Not your patient")
    if kind is not None and kind not in ("history", "diagnoses", "prescriptions", "labs"): raise HTTPException(400, "Bad kind")
@app.put("/patients/{pid}/clinical/{kind}/{i}")
async def edit_clin(pid: str, kind: str, i: int, b: EditText, u=Depends(need("doctor"))):
    await _own(u, pid, kind); L = (await db.clinical.find_one({"patient_id": pid}) or {}).get(kind, [])
    if not 0 <= i < len(L): raise HTTPException(404, "Entry not found")
    L[i].update(text=b.text, edited_by=u["name"], edited_at=now()); await db.clinical.update_one({"patient_id": pid}, {"$set": {kind: L}}); return {"ok": True}
@app.delete("/patients/{pid}/clinical/{kind}/{i}")
async def del_clin(pid: str, kind: str, i: int, u=Depends(need("doctor"))):
    await _own(u, pid, kind); L = (await db.clinical.find_one({"patient_id": pid}) or {}).get(kind, [])
    if not 0 <= i < len(L): raise HTTPException(404, "Entry not found")
    L.pop(i); await db.clinical.update_one({"patient_id": pid}, {"$set": {kind: L}}); return {"ok": True}
@app.put("/patients/{pid}/notes/{nid}")
async def edit_note(pid: str, nid: str, b: Note, u=Depends(need("doctor"))):
    await _own(u, pid)
    r = await db.notes.update_one({"_id": oid(nid), "patient_id": pid}, {"$set": {**b.dict(), "edited_by": u["name"], "edited_at": now()}})
    if not r.matched_count: raise HTTPException(404, "Note not found")
    return {"ok": True}
@app.delete("/patients/{pid}/notes/{nid}")
async def del_note(pid: str, nid: str, u=Depends(need("doctor"))):
    await _own(u, pid); await db.notes.delete_one({"_id": oid(nid), "patient_id": pid}); return {"ok": True}
