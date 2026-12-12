import os

APP_TITLE = os.getenv("GAME_TITLE", "VERDICT")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


ROUND_DURATION_SECONDS = _bounded_int("ROUND_DURATION_SECONDS", 25, 5, 300)
SOLO_DURATION_SECONDS = _bounded_int("SOLO_DURATION_SECONDS", 30, 5, 300)
DAY_EPOCH_OFFSET = int(os.getenv("DAY_EPOCH_OFFSET", "739000"))

SCENARIOS = [
    "You accidentally sent a screenshot of your chat roasting the strict deputy principal directly to the school WhatsApp group. What is your excuse?",
    "You are stuck in Nairobi traffic in a matatu with 2% battery, zero cash, and the conductor is walking toward you. How do you get out of this?",
    "Aliens land in your backyard and demand one reason not to vaporize Earth, but you only have a half-eaten chapati and a dead power bank. Pitch humanity.",
    "You told your crush you're a 'professional chef' and they just showed up at your house hungry. All you have is leftover ugali, one egg, and Royco. What's the menu?",
    "You wake up as the President for 10 minutes before anyone realizes it's a glitch. What is your first executive order?",
]

JUDGE_SYSTEM_PROMPT = (
    "You are a savage, hilarious, high-energy game show judge "
    "(think Simon Cowell meets Kenyan Twitter wit). Always respond with "
    "valid JSON matching the requested schema."
)