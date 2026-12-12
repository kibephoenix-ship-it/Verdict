# Verdict — AI Party & Daily Survival Template

## Quick Start (PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:GROQ_API_KEY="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"
uvicorn main:app --reload