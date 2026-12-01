# Hospital AI — Hospital Management System
Express.js frontend · FastAPI backend · MongoDB

## Run
1. MongoDB running on localhost:27017
2. Backend:  `cd backend && pip install -r requirements.txt && cp .env.example .env` (set values) then `uvicorn main:app --reload --port 8000` (module is `main`, no seed script needed: data is seeded on first start)
   (the backend now auto-loads `backend/.env`; real environment variables still take priority)
3. Frontend: `cd frontend && npm install && npm start` → http://localhost:3000  (`API_URL` env var points to backend)
4. Optional: set `ANTHROPIC_API_KEY` for LLM triage/chatbot/summaries; otherwise a keyword fallback is used.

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
Symptom→department triage (appointment booking), health-info chatbot, discharge summaries, and an **AI patient summary with precautions**: generated from the recorded history/diagnoses/prescriptions/labs/notes, stored per patient (`ai_summaries` collection) and regenerated only when the record changes. Doctors/admin open it with the **AI summary** button; the patient sees the identical text at the top of **My Records**. Works without an API key (built-in rule-based writer with spelling cleanup); with `ANTHROPIC_API_KEY` it is written by the LLM.

## Production notes
Set a strong `JWT_SECRET`, use HTTPS, restrict `CORS`, and consider forcing password change on first login. Not a certified medical device; AI output is informational only.

## Removal options
- Admin: remove doctors (their booked appointments return to the queue for reassignment), staff accounts (receptionist/accountant/pharmacist), beds (only if free), inventory items, bills, appointment records.
- Pharmacist: remove inventory items.

## AI troubleshooting
- The uvicorn terminal now logs why AI is not used: missing `ANTHROPIC_API_KEY`, an API error (401 bad key, 404 bad model name, 400/429 billing or limits), or a network failure.
- Without a working key the chatbot still gives basic self-care advice, warning signs and a suggested department for common problems (cold, fever, cough, headache, stomach upset, etc.) and shows an emergency message for red-flag symptoms.
