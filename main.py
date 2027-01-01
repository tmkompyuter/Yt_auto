"""Kripto Shorts ajanı: veri -> analiz -> grafik -> ses -> video -> YouTube."""
import asyncio, json, os, random, re, subprocess, tempfile, traceback
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import requests

from stories import STORIES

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


def scenes(sym, tf, a, prev_result):
    above, below = ("above", "below") if a["bull"] else ("below", "above")
    out = []
    if prev_result:
        out.append(("SCORECARD", f"Our last {sym} setup {prev_result}."))
    out += [
        ("THESIS", f"{sym} is {a['distance']:.1%} away from its key level. The {FRAMES[tf]} trend is {'up' if a['bull'] else 'down'}."),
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
    for attempt in range(1, 7):
        try:
            await edge_tts.Communicate(text, VOICE, rate="+8%").save(str(path))
            return
        except Exception as e:
            if attempt == 6:
                raise
            print(f"Ses servisi hatası ({type(e).__name__}), {attempt}. deneme")
            await asyncio.sleep(10 * attempt)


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


def duration(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p=0", str(path)]))


def render_story(tmp, story, fps=10):
    """Grafik akarak çizilir, altyazı konuşmayla birlikte 4'er kelime ilerler."""
    mp3 = tmp / "voice.mp3"
    text = " ".join(story["lines"]) + " Not financial advice."
    asyncio.run(speak(text, mp3))
    total = int(duration(mp3) * fps) + 1
    words = text.split()
    chunks = [" ".join(words[i:i + 4]) for i in range(0, len(words), 4)]
    labels, values = zip(*story["points"])
    n = len(values) - 1
    fig = plt.figure(figsize=(5.4, 9.6), dpi=200, facecolor=BG)
    ax = fig.add_axes([0.1, 0.36, 0.8, 0.38], facecolor=BG)
    if story["log"]:
        ax.set_yscale("log")
    ax.plot(range(n + 1), values, alpha=0)  # eksen sınırlarını sabitle
    ax.set_xlim(-0.3, n + 0.3)
    ax.axis("off")
    for i, label in enumerate(labels):
        ax.text(i, -0.03 - 0.05 * (i % 2), label, transform=ax.get_xaxis_transform(),
                color="#8a93a3", ha="center", va="top", fontsize=8)
    color = UP if values[-1] >= values[0] else DOWN
    line, = ax.plot([], [], color=color, lw=4)
    dot, = ax.plot([], [], "o", color=GOLD, ms=10)
    import textwrap
    fig.text(0.5, 0.86, textwrap.fill(story["title"], 22), color=GOLD, ha="center", va="center", fontsize=24, weight="bold")
    caption = fig.text(0.5, 0.2, "", color=FG, ha="center", va="center", fontsize=21, weight="bold")
    fig.text(0.5, 0.04, "Not financial advice · Chart is approximate and simplified", color="#8a93a3", ha="center", fontsize=8)
    for f in range(total):
        p = min(f / (total * 0.85), 1) * n
        k = min(int(p), n - 1)
        t = p - k
        a, b = values[k], values[k + 1]
        y = a * (b / a) ** t if story["log"] else a + (b - a) * t
        line.set_data([*range(k + 1), p], [*values[:k + 1], y])
        dot.set_data([p], [y])
        caption.set_text(textwrap.fill(chunks[min(f * len(chunks) // total, len(chunks) - 1)], 20))
        fig.savefig(tmp / f"f{f:05d}.png", facecolor=BG)
    plt.close(fig)
    final = tmp / "final.mp4"
    ffmpeg("-framerate", str(fps), "-i", str(tmp / "f%05d.png"), "-i", str(mp3), "-r", "30",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-shortest", str(final))
    return final


def pick_quiz(history):
    """Gerçek geçmişten rastgele bir kesit: 60 gün gösterilir, sonraki 10 gün saklanır."""
    syms = list(SYMBOLS)
    random.shuffle(syms)
    for sym in syms:
        try:
            cs = candles(SYMBOLS[sym], 1440)
        except Exception as e:
            print(f"{sym}: {e}")
            continue
        for _ in range(20):
            if len(cs) < 70:
                break
            i = random.randrange(len(cs) - 69)
            day = datetime.fromtimestamp(cs[i + 59]["t"], timezone.utc).date()
            key = f"quiz|{sym}|{day}"
            if key not in history:
                return key, sym, cs[i:i + 70], day
    return None


def quiz_frame(path, cs, shown, head, sub):
    fig = plt.figure(figsize=(5.4, 9.6), dpi=200, facecolor=BG)
    ax = fig.add_axes([0.06, 0.27, 0.88, 0.5], facecolor=BG)
    for i, c in enumerate(cs[:shown]):
        col = UP if c["c"] >= c["o"] else DOWN
        ax.vlines(i, c["l"], c["h"], color=col, lw=1)
        ax.bar(i, abs(c["c"] - c["o"]) or c["c"] * 1e-4, bottom=min(c["o"], c["c"]), color=col, width=0.7)
    ax.axvline(59.5, color=GOLD, ls="--", lw=1)
    ax.set_xlim(-1, 70)
    ax.set_ylim(min(c["l"] for c in cs), max(c["h"] for c in cs))
    ax.axis("off")
    fig.text(0.5, 0.87, head, color=GOLD, ha="center", va="center", fontsize=28, weight="bold")
    fig.text(0.5, 0.17, sub, color=FG, ha="center", va="center", fontsize=18, weight="bold")
    fig.text(0.5, 0.04, "Not financial advice \u00b7 Data: Kraken", color="#8a93a3", ha="center", fontsize=9)
    fig.savefig(path, facecolor=BG)
    plt.close(fig)


def render_quiz(tmp, sym, cs, day):
    up = cs[-1]["c"] > cs[59]["c"]
    change = cs[-1]["c"] / cs[59]["c"] - 1
    word = "UP" if up else "DOWN"
    clips = []

    def clip(name, png, audio_args):
        out = tmp / f"{name}.mp4"
        ffmpeg("-loop", "1", "-framerate", "30", "-i", str(png), *audio_args, "-c:v", "libx264",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "1", "-shortest", str(out))
        clips.append(f"file '{out}'")

    def say(name, shown, head, sub, text):
        png, mp3 = tmp / f"{name}.png", tmp / f"{name}.mp3"
        quiz_frame(png, cs, shown, head, sub)
        asyncio.run(speak(text, mp3))
        clip(name, png, ["-i", str(mp3)])

    silence = ["-f", "lavfi", "-t", "1", "-i", "anullsrc=r=48000:cl=mono"]
    say("ask", 60, "UP or DOWN?", "Next 10 days. Comment now.",
        "Up or down? Guess the next ten days, and comment before the reveal.")
    for n in (3, 2, 1):
        png = tmp / f"c{n}.png"
        quiz_frame(png, cs, 60, str(n), "Lock in your guess")
        clip(f"c{n}", png, silence)
    for shown in range(61, 70):
        png = tmp / f"r{shown}.png"
        quiz_frame(png, cs, shown, "...", "Revealing")
        clip(f"r{shown}", png, ["-f", "lavfi", "-t", "0.3", "-i", "anullsrc=r=48000:cl=mono"])
    say("end", 70, f"{word} {change:+.1%}", f"{sym}, from {day}\nWere you right?",
        f"It went {word.lower()}. This was {sym}. Were you right? Tell me in the comments.")
    (tmp / "list.txt").write_text("\n".join(clips))
    final = tmp / "final.mp4"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"), "-c", "copy", str(final))
    return final


def telegram(method, chat_env, files=None, **data):
    """Telegram hatası YouTube yüklemesini bozmaz. Token içeren adres loga yazılmaz."""
    token, chat = os.getenv("TG_TOKEN"), os.getenv(chat_env)
    if not token or not chat:
        return None
    try:
        res = requests.post(f"https://api.telegram.org/bot{token}/{method}",
                            data={"chat_id": chat, **data}, files=files, timeout=180).json()
        if not res.get("ok"):
            print(f"::warning::Telegram {method} ({chat_env}): {res.get('description')}")
            return None
        return res["result"]
    except Exception as e:
        print(f"::warning::Telegram {method} ({chat_env}): {type(e).__name__}")
        return None


def check_telegram():
    """Deneme modunda: kanala bir şey atmadan botun yetkisini kontrol et, gruba test mesajı gönder."""
    bot = (os.getenv("TG_TOKEN") or "").split(":")[0]
    member = telegram("getChatMember", "TG_CHANNEL", user_id=bot)
    if member:
        print(f"::notice::Kanaldaki bot durumu: {member['status']}")
    if telegram("sendMessage", "TG_CHAT", text="Test: deneme çalışması tamamlandı, bildirimler buraya gelecek."):
        print("::notice::Gruba test mesajı gönderildi")


def publish(video, title, description, hold=False):
    if DRY_RUN:
        Path("output").mkdir(exist_ok=True)
        Path("output/preview.mp4").write_bytes(video.read_bytes())
        print("Deneme modu:", title)
        check_telegram()
        return None
    if hold:
        os.environ["PRIVACY"] = "private"
    vid = upload(video, title, description)
    sent = None
    with open(video, "rb") as f:
        sent = None if hold else telegram("sendVideo", "TG_CHANNEL", files={"video": f},
                        caption=f"{title}\n\n{description}"[:1024], supports_streaming="true")
    private = (os.getenv("PRIVACY") or "private") != "public"
    telegram("sendMessage", "TG_CHAT",
             text=f"YouTube'a yüklendi{' (gizli)' if private else ''}: https://youtu.be/{vid}\n"
                  f"Telegram kanalı: {'gönderildi' if sent else 'bekletildi (hikâye doğrulanmadı)' if hold else 'GÖNDERİLEMEDİ'}")
    print(f"::notice::https://youtu.be/{vid} telegram={'ok' if sent else 'yok'}")
    return vid


def main():
    history = json.loads(HISTORY.read_text()) if HISTORY.exists() else {}
    story = next((x for x in STORIES if f"story|{x['id']}" not in history), None)
    # Sırayla: hikâye, "Up or down?", seviye analizi
    turn = len(history) % 3
    quiz = pick_quiz(history) if turn == 1 or (turn == 0 and not story) else None
    chosen = pick(history) if turn == 2 or (not story and not quiz) else None
    if not chosen and not story and not quiz:
        print("Yeni içerik yok: stories.py dosyasına hikâye ekleyin.")
        return
    with tempfile.TemporaryDirectory() as d:
        if chosen:
            _, key, sym, tf, cs, a = chosen
            past = [k for k in history if k.startswith(f"{sym}|{tf}|")]
            prev = score(history[max(past, key=lambda k: history[k]["candle"])], cs) if past else None
            parts = scenes(sym, tf, a, prev)
            video = render(Path(d), sym, tf, cs, a, parts)
            title = f"{sym} {FRAMES[tf]}: {money(a['trigger'])} is the key level #Shorts"
            text, record = "\n".join(t for _, t in parts), dict(a)
        elif quiz:
            key, sym, cs, day = quiz
            video = render_quiz(Path(d), sym, cs, day)
            number = sum(k.startswith("quiz|") for k in history) + 1
            title = f"Up or down? Guess the chart #{number} #Shorts"
            text = "Comment your guess before the reveal. Not financial advice."
            record = {}
        else:
            key = f"story|{story['id']}"
            video = render_story(Path(d), story)
            title = f"{story['title']} #Shorts"
            text = " ".join(story["lines"]) + "\n\nNot financial advice. Chart values are approximate."
            record = {}
        vid = publish(video, title, text,
                      hold=key.startswith("story|") and os.getenv("STORIES_VERIFIED") != "true")
    if vid:
        history[key] = {**record, "video_id": vid}
        HISTORY.write_text(json.dumps(history, indent=2))
        print("Yüklendi:", vid)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # hata ayrıntısı GitHub çalışma sayfasında görünsün
        print("::error::" + traceback.format_exc()[-1500:].replace("%", "%25").replace("\n", "%0A"))
        raise
