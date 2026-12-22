"""Fake Iris backend + the built app (see run.sh). argv: DIST PORT. GET /_ctl?key=val flips a fault, GET /_log = what the app did.
Faults: chat=ok|fail|timeout  hang=1 (accept, never answer)  down=1 (503)  cam=on|cut  badboard=1 (a reply with fields missing)
sounds=on|off|none (none = a runtime from before the switch)  muted=1"""
import asyncio, base64, sys, time
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI()
C = {"chat": "ok", "cam": "on", "sounds": "none"}
CHAT, OPENS, REFUSED = [], [0], [0]
GIF = base64.b64decode("R0lGODdhAQABAIAAAP///////ywAAAAAAQABAAACAkQBADs=")   # any image will do


@app.middleware("http")
async def faults(req: Request, nxt):
    if req.url.path.startswith("/api"):
        while C.get("hang") == "1":
            await asyncio.sleep(0.2)
        if C.get("down") == "1":
            REFUSED[0] += req.url.path == "/api/v1/health"
            return JSONResponse({}, 503)
    return await nxt(req)


@app.get("/_ctl")
async def ctl(req: Request):
    C.update(req.query_params)
    return C


@app.get("/_log")
async def log():
    return {"chat": CHAT, "mjpeg_opens": OPENS[0], "refused": REFUSED[0]}


@app.get("/api/v1/health")
async def health():
    return {"ok": True}


@app.get("/api/v1/snapshot")
async def snapshot():
    return {"ok": True, "ts": time.time(), "mood": {"primary_emotion": "calmness"}, "tts": {"enabled": True},
            "connectivity": {"online": True, "wan": True, "lan": True}}


@app.get("/api/v1/app/status_board")
async def board():
    if C.get("badboard") == "1":
        return {"ok": True}
    return {"ok": True, "ts": time.time(), "host": {"role": "server", "hostname": "x"}, "model": "m", "sample_age_s": 1,
            "links": {}}


@app.get("/api/v1/chat/history")
async def history():
    return {"ok": True, "messages": CHAT}


@app.post("/api/v1/chat")
async def chat(req: Request):
    if C["chat"] == "fail":
        return JSONResponse({}, 503)
    CHAT.append({"role": "user", "content": (await req.json())["message"], "ts": time.time()})
    if C["chat"] == "timeout":     # orb_http's answer when a turn takes longer than its 60 s long-poll
        return {"ok": False, "request_id": "r1", "error": "timeout — Iris did not answer within 60s"}
    return {"ok": True, "reply": "hi"}


@app.get("/api/v1/voice_input")
async def voice_input():
    return {"ok": True, "muted": C.get("muted") == "1"}


@app.api_route("/api/v1/hear_sounds", methods=["GET", "POST"])
async def hear_sounds(req: Request):
    if C["sounds"] == "none":
        return JSONResponse({}, 404)
    if req.method == "POST":
        C["sounds"] = "on" if (await req.json())["on"] else "off"
    return {"ok": True, "on": C["sounds"] == "on", "sounds": []}


@app.post("/api/v1/voice_input/toggle")
async def voice_toggle(req: Request):
    C["muted"] = "1" if (await req.json())["muted"] else "0"
    return await voice_input()


@app.get("/api/v1/camera/mjpeg")
async def mjpeg():
    OPENS[0] += 1

    async def frames():
        while C["cam"] == "on":
            yield b"--frame\r\nContent-Type: image/gif\r\n\r\n" + GIF + b"\r\n"
            await asyncio.sleep(0.1)
    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.websocket("/ws")
async def ws(w: WebSocket):
    await w.accept()
    try:
        while True:
            await w.receive_text()
    except Exception:
        pass


app.mount("/", StaticFiles(directory=sys.argv[1], html=True))
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]), log_level="error")
