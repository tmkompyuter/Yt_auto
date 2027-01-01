"""Kripto Shorts ajanı: veri -> analiz -> grafik -> ses -> video -> YouTube."""
import asyncio, json, os, re, subprocess, tempfile
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import requests

HISTORY = Path("history.json")
SYMBOLS = {"BTC": "XBTUSD", "ETH": "ETHUSD", "SOL": "SOLUSD", "XRP": "XRPUSD", "ADA": "ADAUSD"}
FRAMES = {240: "4H", 1440: "Daily"}
VOICE = os.getenv("VOICE", "en-US-AndrewNeural")
DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"
BG, FG, UP, DOWN, GOLD = "#0b0f17", "#e8ecf1", "#26c281", "#ef5350", "#f5c542"
RISK = "This is not financial advice. Crypto markets are highly risky."


def candles(pair, interval):
    r = requests.get("https://api.kraken.com/0/public/OHLC",
                     params={"pair": pair, "interval": interval}, timeout=30)
    r.raise_for_status()
    data = r.json()
    if data["error"]:
        raise RuntimeError(data["error"])
    rows = next(v for k, v in data["result"].items() if k != "last")[:-1]  # açık mumu at
    return [dict(t=int(x[0]), o=float(x[1]), h=float(x[2]), l=float(x[3]), c=float(x[4])) for x in rows]


def ema(values, n):
    k, e = 2 / (n + 1), values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def analyze(cs):
    closes = [c["c"] for c in cs]
    window = cs[-49:-1]  # son mum hariç: kırılım tespit edilebilsin
    res, sup = max(c["h"] for c in window), min(c["l"] for c in window)
    bull = ema(closes, 20) > ema(closes, 50)
    price = closes[-1]
    trigger, invalid = (res, sup) if bull else (sup, res)
    return dict(price=price, res=res, sup=sup, bull=bull, trigger=trigger, invalid=invalid,
                distance=abs(price - trigger) / price, candle=cs[-1]["t"])


def score(prev, cs):
    """Önceki senaryo: hangi seviye önce kapanışla geçildi?"""
    for c in (x for x in cs if x["t"] > prev["candle"]):
        sign = 1 if prev["bull"] else -1
        if sign * (c["c"] - prev["trigger"]) > 0:
            return "played out: the breakout happened"
        if sign * (c["c"] - prev["invalid"]) < 0:
            return "failed: the setup was invalidated"
    return "is still open"


def pick(history):
    options = []
    for sym, pair in SYMBOLS.items():
        for tf in FRAMES:
            try:
                cs = candles(pair, tf)
            except Exception as e:
                print(f"{sym} {tf}: {e}")
                continue
            a = analyze(cs)
            day = datetime.fromtimestamp(a["candle"], timezone.utc).date()
            key = f"{sym}|{tf}|{day}"
            fresh = a["sup"] <= a["price"] <= a["res"]  # zaten kırılmış olanı atla
            if key not in history and fresh:
                options.append((a["distance"], key, sym, tf, cs, a))
    return min(options, key=lambda x: x[0]) if options else None


def money(v):
    s = f"{v:,.0f}" if v >= 1000 else f"{v:.2f}" if v >= 10 else f"{v:.4f}"
    return s


def hook(sym, a):
    """AI yalnızca rakamsız bir giriş cümlesi yazar; sayılar koddan gelir."""
    fallback = f"{sym} is approaching a decision zone."
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return fallback
    model = os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite"
    prompt = (f"Write one intriguing opening sentence in English, max 12 words, about {sym}. "
              f"Trend is {'up' if a['bull'] else 'down'}. No numbers, promises, buy/sell calls or cliches. "
              "Return only the sentence.")
    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=60)
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"')
        return text if 0 < len(text) < 120 and not re.search(r"\d|\n", text) else fallback
    except Exception as e:
        print("Gemini unavailable:", type(e).__name__)
        return fallback


def scenes(sym, tf, a, prev_result):
    above, below = ("above", "below") if a["bull"] else ("below", "above")
    out = []
    if prev_result:
        out.append(("SCORECARD", f"Our last {sym} setup {prev_result}."))
    out += [
        ("THESIS", f"{hook(sym, a)} The {FRAMES[tf]} trend is {'up' if a['bull'] else 'down'}."),
        ("KEY LEVELS", f"Resistance {money(a['res'])} dollars, support {money(a['sup'])} dollars."),
        ("BREAKOUT", f"A candle close {above} {money(a['trigger'])} confirms the setup."),
        ("INVALIDATION", f"A close {below} {money(a['invalid'])} cancels it."),
        ("RISK", RISK),
    ]
    return out


def draw(path, sym, tf, cs, a, title, text):
    fig = plt.figure(figsize=(5.4, 9.6), dpi=200, facecolor=BG)
    ax = fig.add_axes([0.04, 0.27, 0.76, 0.52], facecolor=BG)
    view = cs[-60:]
    for i, c in enumerate(view):
        col = UP if c["c"] >= c["o"] else DOWN
        ax.vlines(i, c["l"], c["h"], color=col, lw=1)
        ax.bar(i, abs(c["c"] - c["o"]) or c["c"] * 1e-4, bottom=min(c["o"], c["c"]), color=col, width=0.7)
    show = {"KEY LEVELS": ["res", "sup"], "BREAKOUT": ["trigger"], "INVALIDATION": ["invalid"],
            "RISK": ["res", "sup"]}.get(title, [])
    for name in show:
        color = GOLD if name == "trigger" else DOWN if name == "invalid" else FG
        ax.axhline(a[name], color=color, ls="--", lw=1.5)
        ax.text(len(view) + 1, a[name], money(a[name]), color=color, va="center", fontsize=9)
    ax.axis("off")
    fig.text(0.5, 0.91, f"{sym}/USD · {FRAMES[tf]}", color=FG, ha="center", fontsize=18)
    fig.text(0.5, 0.84, title, color=GOLD, ha="center", fontsize=26, weight="bold")
    import textwrap
    fig.text(0.5, 0.18, textwrap.fill(text, 32), color=FG, ha="center", va="center", fontsize=15)
    fig.text(0.5, 0.04, "Not financial advice · Data: Kraken", color="#8a93a3", ha="center", fontsize=9)
    fig.savefig(path, facecolor=BG)
    plt.close(fig)


async def speak(text, path):
    import edge_tts
    await edge_tts.Communicate(text, VOICE, rate="+8%").save(str(path))


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def render(tmp, sym, tf, cs, a, parts):
    clips = []
    for i, (title, text) in enumerate(parts):
        png, mp3, mp4 = tmp / f"{i}.png", tmp / f"{i}.mp3", tmp / f"{i}.mp4"
        draw(png, sym, tf, cs, a, title, text)
        asyncio.run(speak(text, mp3))
        ffmpeg("-loop", "1", "-framerate", "30", "-i", str(png), "-i", str(mp3),
               "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-ar", "48000", "-shortest", str(mp4))
        clips.append(f"file '{mp4}'")
    (tmp / "list.txt").write_text("\n".join(clips))
    final = tmp / "final.mp4"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"), "-c", "copy", str(final))
    return final


def upload(path, title, description):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"],
                        client_id=os.environ["YT_CLIENT_ID"],
                        client_secret=os.environ["YT_CLIENT_SECRET"],
                        token_uri="https://oauth2.googleapis.com/token")
    body = {"snippet": {"title": title[:100], "description": description, "categoryId": "27",
                        "tags": ["crypto", "trading", "analysis"]},
            "status": {"privacyStatus": os.getenv("PRIVACY") or "private",
                       "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}}
    yt = build("youtube", "v3", credentials=creds)
    return yt.videos().insert(part="snippet,status", body=body,
                              media_body=MediaFileUpload(str(path), resumable=True)).execute()["id"]


def main():
    history = json.loads(HISTORY.read_text()) if HISTORY.exists() else {}
    chosen = pick(history)
    if not chosen:
        print("Yeni senaryo yok.")
        return
    _, key, sym, tf, cs, a = chosen
    past = [k for k in history if k.startswith(f"{sym}|{tf}|")]
    prev = score(history[max(past, key=lambda k: history[k]["candle"])], cs) if past else None
    parts = scenes(sym, tf, a, prev)
    with tempfile.TemporaryDirectory() as d:
        video = render(Path(d), sym, tf, cs, a, parts)
        title = f"{sym} {FRAMES[tf]}: {money(a['trigger'])} is the key level #Shorts"
        if DRY_RUN:
            Path("output").mkdir(exist_ok=True)
            Path("output/preview.mp4").write_bytes(video.read_bytes())
            print("Deneme modu:", title)
            return
        vid = upload(video, title, "\n".join(t for _, t in parts))
    history[key] = {**a, "video_id": vid}
    HISTORY.write_text(json.dumps(history, indent=2))
    print("Yüklendi:", vid)


if __name__ == "__main__":
    main()
