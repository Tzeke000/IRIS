#!/home/iris/venvs/android/bin/python
"""YouTube Shorts upload via the official Data API (Zeke 12-21: "yes I would like that a lot").
   yt_upload.py auth                      — one-time consent: prints a URL; the A71 opens it (adb reverse → this server), Zeke taps Allow
   yt_upload.py upload FILE TITLE [DESC]  — public upload, not made for kids, no AI label (Zeke: the music is his)
Client: ~/.config/iris/yt_client_secret.json (Testing ⇒ token expires after 7 days ⇒ re-auth)."""
import os, sys
from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

CFG = os.path.expanduser("~/.config/iris")
SECRET, TOKEN = f"{CFG}/yt_client_secret.json", f"{CFG}/yt_token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
PORT = 8765


def auth():
    flow = InstalledAppFlow.from_client_secrets_file(SECRET, SCOPES)
    creds = flow.run_local_server(port=PORT, open_browser=False, timeout_seconds=600,
                                  authorization_prompt_message="OPEN ON THE A71: {url}", success_message="Done — Iris can upload now. You can close this tab.")
    open(TOKEN, "w").write(creds.to_json()); os.chmod(TOKEN, 0o600)
    return "✓ authorised"


def creds():
    c = Credentials.from_authorized_user_file(TOKEN, SCOPES)
    if not c.valid:
        c.refresh(Request()); open(TOKEN, "w").write(c.to_json())
    return c


def upload(path, title, desc=""):
    body = {"snippet": {"title": title, "description": desc, "categoryId": "10"},   # 10 = Music
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": False}}
    req = build("youtube", "v3", credentials=creds()).videos().insert(
        part="snippet,status", body=body, media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return f"✓ https://youtube.com/shorts/{resp['id']}"


if __name__ == "__main__":
    cmd, *a = sys.argv[1:] or ["help"]
    print(auth() if cmd == "auth" else upload(*a) if cmd == "upload" else __doc__)
