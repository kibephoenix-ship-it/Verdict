import json
import os
import random
import string
from datetime import date
from typing import Dict, List
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from groq import Groq
from pydantic import BaseModel, ConfigDict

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
groq_client = Groq(api_key=os.environ.get("GROQ_API_KEY"))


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
    completion = groq_client.chat.completions.create(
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


@app.get("/api/config")
async def get_config():
    return {
        "title": APP_TITLE,
        "round_duration": ROUND_DURATION_SECONDS,
        "solo_duration": SOLO_DURATION_SECONDS,
    }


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
async def daily_solo(payload: dict):
    scenario, day_number = get_daily_scenario()
    pitch = payload.get("pitch", "").strip() or "I froze and did nothing."
    judgment_json = await run_ai_judge(scenario, {"You": pitch})
    return {"scenario": scenario, "day_number": day_number, "judgment": judgment_json}


@app.websocket("/ws/{room_code}/{nickname}")
async def websocket_endpoint(websocket: WebSocket, room_code: str, nickname: str):
    room_code = room_code.upper()
    if room_code not in rooms:
        await websocket.close(code=4004)
        return

    room = rooms[room_code]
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


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def serve_index():
    return FileResponse("static/index.html")