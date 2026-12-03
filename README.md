# Hospital AI — Hospital Management System
Express.js frontend · FastAPI backend · MongoDB

## Run
1. MongoDB running on localhost:27017
2. Backend:  `cd backend && pip install -r requirements.txt && cp .env.example .env` (set values) then `uvicorn main:app --reload --port 8000` (module is `main`, no seed script needed: data is seeded on first start)
   (the backend now auto-loads `backend/.env`; real environment variables still take priority)
3. Frontend: `cd frontend && npm install && npm start` → http://localhost:3000  (`API_URL` env var points to backend)
4. Optional: set `GEMINI_API_KEY` for LLM triage/chatbot/summaries; otherwise a keyword fallback is used.

## First start seeds
- Admin: `admin` / `Admin@123` (change immediately)
- 15 doctors (DOC001–DOC015: 10 Senior, 5 Junior, across 10 departments). Temporary passwords are shown to admin in **Doctors → Copy Credentials**.
- Staff demo logins: receptionist/Receptionist@123, accountant/Accountant@123, pharmacist/Pharmacist@123 (change them)
- Patients self-register (login = email).

## Roles & permissions (enforced in backend `need(...)` dependencies AND frontend menus)
| Role | Access |
|---|---|
| admin | Analytics, doctor directory/credentials, scheduling, staff, beds, admissions, billing, inventory, patient records (read) |
| doctor | Only assigned patients (patients with a scheduled/completed appointment with them): clinical profile, notes, reports |
| patient | Own appointments/requests, own records, reports, bills |
| receptionist | Admissions, beds, patient list |
| accountant | Billing |
| pharmacist | Inventory |

## AI features
Symptom→department triage (appointment booking), health-info chatbot, discharge summaries, and an **AI patient summary with precautions**: generated from the recorded history/diagnoses/prescriptions/labs/notes, stored per patient (`ai_summaries` collection) and regenerated only when the record changes. Doctors/admin open it with the **AI summary** button; the patient sees the identical text at the top of **My Records**. Works without an API key (built-in rule-based writer with spelling cleanup); with `GEMINI_API_KEY` it is written by the LLM.

## Production notes
Set a strong `JWT_SECRET`, use HTTPS, restrict `CORS`, and consider forcing password change on first login. Not a certified medical device; AI output is informational only.

## Removal options
- Admin: remove doctors (their booked appointments return to the queue for reassignment), staff accounts (receptionist/accountant/pharmacist), beds (only if free), inventory items, bills, appointment records.
- Pharmacist: remove inventory items.

## AI troubleshooting
- The uvicorn terminal now logs why AI is not used: missing `GEMINI_API_KEY`, an API error (401 bad key, 404 bad model name, 400/429 billing or limits), or a network failure.
- Without a working key the chatbot still gives basic self-care advice, warning signs and a suggested department for common problems (cold, fever, cough, headache, stomach upset, etc.) and shows an emergency message for red-flag symptoms.

## v6.1 fixes
- **Past appointments blocked**: `PUT /appointments/{id}/schedule` rejects any date/time earlier than the current minute in the hospital timezone (`HOSPITAL_TZ`, default `Asia/Kolkata`; needs `tzdata`, now in requirements). Availability only lists upcoming slots, the date picker's minimum is today, and `GET /hospital-time` gives the UI the server clock.
- **Triage keywords**: weighted, word-boundary regexes; the bare word "pain" no longer implies Orthopedics. Digestive complaints -> General Medicine (no GI department exists); Orthopedics only for bone/joint/back/knee/shoulder/fracture/muscle problems. The LLM prompt carries the same guidance.
- **Inventory**: quantity (and reorder level) must be a whole number >= 0 on add and update, enforced in the backend and in the UI.
- **Admissions**: a patient with an `admitted` record cannot be admitted again until discharged. Backed by a partial unique index on `admissions.patient_id` (status = admitted), created at startup, and an atomic bed claim.
- **Scheduling**: only `requested` appointments can be scheduled; the update itself is conditional on that status.
- **Follow-up requests**: when a doctor saves a follow-up note with a *next appointment* date, a `requested` appointment is created automatically (marked `followup`, with the doctor's preferred date and doctor). The admin sees it under Appointments; **Schedule** pre-fills the department, date and doctor, and the admin only picks the time. Editing the note's date updates the pending request, clearing the date or deleting the note removes it; requests already scheduled are never touched. Past dates are rejected.
- **Edit-note fix**: opening a patient profile now clears the stale "editing note" id (this caused "Note not found").
