import json
import os
import random
import string
from pathlib import Path
from datetime import date
from typing import Dict, List
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from groq import Groq
from pydantic import BaseModel, ConfigDict, Field

from config import (
    APP_TITLE,
    DAY_EPOCH_OFFSET,
    GROQ_MODEL,
    JUDGE_SYSTEM_PROMPT,
    ROUND_DURATION_SECONDS,
    SCENARIOS,
    SOLO_DURATION_SECONDS,
)

app = FastAPI(title=APP_TITLE)
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
groq_client = None


def get_groq_client() -> Groq:
    global groq_client
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured")
    if groq_client is None:
        groq_client = Groq(api_key=api_key)
    return groq_client


class StrictBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlayerVerdict(StrictBaseModel):
    player_name: str
    score: int
    roast: str
    survived: bool


class RoundJudgment(StrictBaseModel):
    winner_name: str
    judge_summary: str
    results: List[PlayerVerdict]


class PitchPayload(StrictBaseModel):
    pitch: str = Field(default="", max_length=280)


class ScenarioPayload(StrictBaseModel):
    category: str
    title: str
    description: str


def build_strict_schema(model_cls: type[BaseModel]) -> dict:
    """Convert a Pydantic model into a Groq-compatible strict JSON Schema."""
    schema = model_cls.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node: dict) -> dict:
        if "$ref" in node:
            ref_name = node["$ref"].split("/")[-1]
            return resolve(dict(defs[ref_name]))
        resolved = {k: v for k, v in node.items() if k != "$defs"}
        if "properties" in resolved:
            resolved["properties"] = {
                k: resolve(v) for k, v in resolved["properties"].items()
            }
            resolved["required"] = list(resolved["properties"].keys())
            resolved["additionalProperties"] = False
        if "items" in resolved and isinstance(resolved["items"], dict):
            resolved["items"] = resolve(resolved["items"])
        return resolved

    return resolve(schema)


JUDGE_SCHEMA = build_strict_schema(RoundJudgment)


class Room:
    def __init__(self, code: str):
        self.code = code
        self.players: Dict[str, WebSocket] = {}
        self.host: str = ""
        self.state: str = "LOBBY"
        self.scenario: str = ""
        self.submissions: Dict[str, str] = {}
        self.scores: Dict[str, int] = {}

    async def broadcast(self, payload: dict):
        dead = []
        for name, ws in self.players.items():
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(name)
        for name in dead:
            self.players.pop(name, None)


rooms: Dict[str, Room] = {}


def generate_room_code() -> str:
    while True:
        code = "".join(random.choices(string.ascii_uppercase, k=4))
        if code not in rooms:
            return code


def get_daily_scenario() -> tuple[str, int]:
    ordinal = date.today().toordinal()
    return SCENARIOS[ordinal % len(SCENARIOS)], ordinal - DAY_EPOCH_OFFSET


async def run_ai_judge(scenario: str, submissions: Dict[str, str]) -> str:
    formatted_pitches = "\n".join(
        [f'- {name}: "{pitch}"' for name, pitch in submissions.items()]
    )
    prompt = f"""
Scenario: {scenario}

Player Pitches:
{formatted_pitches}

Rank every player from 1 to 100 based on creativity, humor, and whether their plan would actually work.
Roast weak excuses mercilessly (keep it PG-13 and fun), praise clever ones, and crown the single best winner.
"""
    try:
        completion = get_groq_client().chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "round_judgment",
                    "strict": True,
                    "schema": JUDGE_SCHEMA,
                },
            },
            temperature=0.9,
        )
        content = completion.choices[0].message.content or "{}"
        validated = RoundJudgment.model_validate(json.loads(content))
        return validated.model_dump_json()
    except Exception:
        # Keep gameplay available if the provider is missing or temporarily unavailable.
        results = []
        for index, (name, pitch) in enumerate(submissions.items()):
            score = max(45, min(92, 58 + len(pitch) % 35 - (index % 7)))
            results.append(
                PlayerVerdict(
                    player_name=name,
                    score=score,
                    roast="The backup judge smells a survival plan assembled at the last minute. Bold, chaotic, and somehow still standing.",
                    survived=score >= 60,
                )
            )
        results.sort(key=lambda item: item.score, reverse=True)
        fallback = RoundJudgment(
            winner_name=results[0].player_name if results else "No Contest",
            judge_summary="The API judge is unavailable, so the backup court has issued a decisive-ish ruling.",
            results=results,
        )
        return fallback.model_dump_json()


@app.get("/api/config")
async def get_config():
    return {
        "title": APP_TITLE,
        "round_duration": ROUND_DURATION_SECONDS,
        "solo_duration": SOLO_DURATION_SECONDS,
        "ai_configured": bool(os.getenv("GROQ_API_KEY")),
    }


@app.get("/api/health")
async def health():
    return {"status": "ok", "ai_configured": bool(os.getenv("GROQ_API_KEY"))}


@app.post("/api/create-room")
async def create_room():
    code = generate_room_code()
    rooms[code] = Room(code)
    return {"room_code": code}


@app.get("/api/daily-scenario")
async def daily_scenario():
    scenario, day_number = get_daily_scenario()
    return {"scenario": scenario, "day_number": day_number}


@app.post("/api/daily-solo")
async def daily_solo(payload: PitchPayload):
    scenario, day_number = get_daily_scenario()
    pitch = payload.pitch.strip() or "I froze and did nothing."
    judgment_json = await run_ai_judge(scenario, {"You": pitch})
    return {"scenario": scenario, "day_number": day_number, "judgment": judgment_json}


@app.post("/api/scenario-remix")
async def scenario_remix():
    prompt = (
        "Create one hilarious survival scenario for a party game. "
        "Use 2-3 uppercase words for category, a catchy 3-6 word title, "
        "and 2-3 punchy sentences ending with a survival question."
    )
    schema = {
        "type": "object",
        "properties": {
            "category": {"type": "string"},
            "title": {"type": "string"},
            "description": {"type": "string"},
        },
        "required": ["category", "title", "description"],
        "additionalProperties": False,
    }
    try:
        completion = get_groq_client().chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": "Respond only with valid JSON."},
                {"role": "user", "content": prompt},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "survival_scenario",
                    "strict": True,
                    "schema": schema,
                },
            },
            temperature=0.9,
        )
        scenario = ScenarioPayload.model_validate(
            json.loads(completion.choices[0].message.content or "{}")
        )
        return scenario.model_dump()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Scenario generation is temporarily unavailable.",
        ) from exc


@app.websocket("/ws/{room_code}/{nickname}")
async def websocket_endpoint(websocket: WebSocket, room_code: str, nickname: str):
    room_code = room_code.upper()
    nickname = nickname.strip()[:18]
    if room_code not in rooms:
        await websocket.close(code=4004)
        return
    if not nickname:
        await websocket.close(code=4003)
        return

    room = rooms[room_code]
    if len(room.players) >= 8 and nickname not in room.players:
        await websocket.close(code=4002)
        return
    await websocket.accept()

    if not room.players:
        room.host = nickname
    room.players[nickname] = websocket
    room.scores.setdefault(nickname, 0)

    await room.broadcast(
        {
            "type": "LOBBY_UPDATE",
            "players": list(room.players.keys()),
            "host": room.host,
            "scores": room.scores,
        }
    )

    try:
        while True:
            data = await websocket.receive_json()
            action = data.get("type")

            if action == "START_ROUND" and nickname == room.host:
                room.state = "PITCHING"
                room.submissions = {}
                room.scenario = random.choice(SCENARIOS)
                await room.broadcast(
                    {
                        "type": "ROUND_STARTED",
                        "scenario": room.scenario,
                        "duration": ROUND_DURATION_SECONDS,
                    }
                )

            elif action == "SUBMIT_PITCH" and room.state == "PITCHING":
                room.submissions[nickname] = data.get("pitch", "").strip() or "..."
                await room.broadcast(
                    {
                        "type": "PLAYER_SUBMITTED",
                        "submitted_count": len(room.submissions),
                        "total_players": len(room.players),
                    }
                )

                if len(room.submissions) >= len(room.players):
                    room.state = "JUDGING"
                    await room.broadcast({"type": "JUDGING_STARTED"})
                    judgment_json = await run_ai_judge(room.scenario, room.submissions)
                    room.state = "VERDICT"
                    await room.broadcast(
                        {
                            "type": "VERDICT_READY",
                            "judgment": judgment_json,
                        }
                    )

    except WebSocketDisconnect:
        room.players.pop(nickname, None)
        if not room.players:
            rooms.pop(room_code, None)
        else:
            if room.host == nickname:
                room.host = next(iter(room.players))
            await room.broadcast(
                {
                    "type": "LOBBY_UPDATE",
                    "players": list(room.players.keys()),
                    "host": room.host,
                    "scores": room.scores,
                }
            )


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def serve_index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Frontend not found")
    return FileResponse(index_file)