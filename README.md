# Verdict — AI Party & Daily Survival Template

## Quick Start (PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:GROQ_API_KEY="<your-groq-api-key>"
uvicorn main:app --reload