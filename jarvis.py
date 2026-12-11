
import os
import json
import csv
import io
import zipfile
import threading
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime
import socket

_original_getaddrinfo = socket.getaddrinfo

def _ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
    return _original_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

socket.getaddrinfo = _ipv4_only

from apscheduler.schedulers.background import BackgroundScheduler
from youtube_monitor import monitor

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from flask import Flask, request, jsonify, abort, render_template

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
YOUTUBE_API_KEY = os.environ["YOUTUBE_API_KEY"]
YOUTUBE_CHANNEL_ID = "UCpbIOzEUNIbdbGOh8XHzsfw"

WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")

API = f"https://api.telegram.org/bot{BOT_TOKEN}/"
FILE_API = f"https://api.telegram.org/file/bot{BOT_TOKEN}/"
GROQ_API = "https://api.groq.com/openai/v1/chat/completions"

app = Flask(__name__)

@app.route("/voice")
def voice():
    return render_template("voice.html")

def run_youtube_monitor():
    print("JARVIS: YouTube monitor check starting.", flush=True)

    try:
        monitor()
    except Exception as error:
        print("JARVIS: YouTube monitor failed:", repr(error), flush=True)

scheduler = BackgroundScheduler(
    timezone="America/Los_Angeles"
)

scheduler.add_job(
    run_youtube_monitor,
    trigger="interval",
    minutes=15,
    next_run_time=datetime.now(scheduler.timezone),
    id="youtube_monitor",
    replace_existing=True,
    max_instances=1
)

if not scheduler.running:
    scheduler.start()
    print("JARVIS YouTube monitor scheduler started.")
    
# Temporary conversation and analytics memory.
conversation_history = {}
analytics_contexts = {}
processed_updates = set()


def telegram(method, data=None):
    payload = urllib.parse.urlencode(data or {}).encode()
    req = urllib.request.Request(
        API + method,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"}
    )

    print("JARVIS: Sending Telegram API request:", method, flush=True)

    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            result = json.loads(response.read().decode())

        print(
            "JARVIS: Telegram API response received:",
            result.get("ok"),
            flush=True
        )

        if not result.get("ok"):
            raise RuntimeError(
                result.get("description", "Telegram request failed")
            )

        return result

    except Exception as error:
        print("JARVIS TELEGRAM ERROR:", repr(error), flush=True)
        raise


def send_message(message, chat_id=None):
    chat_id = chat_id or CHAT_ID
    message = str(message)

    while message:
        chunk = message[:4000]

        if len(message) > 4000 and "\n" in chunk:
            chunk = chunk.rsplit("\n", 1)[0]

        telegram("sendMessage", {
            "chat_id": chat_id,
            "text": chunk
        })

        message = message[len(chunk):].lstrip()

def get_youtube_analytics_service():
    credentials = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=[
            "https://www.googleapis.com/auth/yt-analytics.readonly",
            "https://www.googleapis.com/auth/yt-analytics-monetary.readonly"
        ]
    )

    return build(
        "youtubeAnalytics",
        "v2",
        credentials=credentials,
        cache_discovery=False
    )

def get_youtube_stats():
    def youtube_request(endpoint, params):
        params["key"] = YOUTUBE_API_KEY
        query = urllib.parse.urlencode(params)
        url = f"https://www.googleapis.com/youtube/v3/{endpoint}?{query}"

        req = urllib.request.Request(
            url,
            headers={"User-Agent": "JARVIS/1.0"}
        )

        with urllib.request.urlopen(req, timeout=25) as response:
            return json.loads(response.read().decode())

    # Get channel information.
    channel_data = youtube_request("channels", {
        "part": "snippet,statistics,contentDetails",
        "id": YOUTUBE_CHANNEL_ID
    })

    items = channel_data.get("items", [])

    if not items:
        return "I couldn't find the configured YouTube channel."

    channel = items[0]
    stats = channel.get("statistics", {})
    snippet = channel.get("snippet", {})

    subscribers = int(stats.get("subscriberCount", 0))
    total_views = stats.get("viewCount", "0")
    total_videos = stats.get("videoCount", "0")

    # Find the channel's uploads playlist.
    uploads_playlist = (
        channel.get("contentDetails", {})
        .get("relatedPlaylists", {})
        .get("uploads")
    )

    videos = []

    if uploads_playlist:
        playlist_data = youtube_request("playlistItems", {
            "part": "snippet,contentDetails",
            "playlistId": uploads_playlist,
            "maxResults": 10
        })

        video_ids = [
            item.get("contentDetails", {}).get("videoId")
            for item in playlist_data.get("items", [])
            if item.get("contentDetails", {}).get("videoId")
        ]

        if video_ids:
            video_data = youtube_request("videos", {
                "part": "snippet,statistics",
                "id": ",".join(video_ids)
            })

            video_lookup = {
                video["id"]: video
                for video in video_data.get("items", [])
            }

            for video_id in video_ids:
                video = video_lookup.get(video_id)

                if video:
                    video_stats = video.get("statistics", {})
                    video_snippet = video.get("snippet", {})

                    videos.append({
                        "title": video_snippet.get("title", "Untitled"),
                        "views": int(video_stats.get("viewCount", 0)),
                        "date": video_snippet.get("publishedAt", "")[:10],
                        "url": f"https://www.youtube.com/watch?v={video_id}"
                    })

    lines = [
        "JARVIS — DETAILED YOUTUBE REPORT",
        "",
        "CHANNEL OVERVIEW",
        f"Channel: {snippet.get('title', 'Sur-Razor')}",
        f"Subscribers: {number(subscribers)}",
        f"Total channel views: {number(total_views)}",
        f"Total videos: {number(total_videos)}",
        "",
        "SUBSCRIBER MILESTONES"
    ]

    milestones = [15000, 25000, 50000, 100000]
    next_milestone = next(
        (milestone for milestone in milestones if milestone > subscribers),
        None
    )

    if next_milestone:
        remaining = next_milestone - subscribers
        progress = subscribers / next_milestone * 100

        lines.append(
            f"Next goal: {number(next_milestone)} subscribers\n"
            f"Progress: {progress:.1f}%\n"
            f"Remaining: {number(remaining)} subscribers"
        )
    else:
        lines.append("All listed subscriber milestones reached.")

    lines += ["", "LATEST UPLOADS"]

    if videos:
        for index, video in enumerate(videos[:5], 1):
            lines.append(
                f"{index}. {video['title']}\n"
                f"   Date: {video['date']} | "
                f"Views: {number(video['views'])}\n"
                f"   {video['url']}"
            )
    else:
        lines.append("No recent uploads were found.")

    lines += [
        "",
        "TOP 5 RECENT VIDEOS BY VIEWS"
    ]

    top_videos = sorted(
        videos,
        key=lambda video: video["views"],
        reverse=True
    )[:5]

    for index, video in enumerate(top_videos, 1):
        lines.append(
            f"{index}. {video['title']}\n"
            f"   {number(video['views'])} views"
        )

    lines += [
        "",
        "PERFORMANCE SUMMARY",
        f"Videos analyzed: {len(videos)}",
    ]

    if videos:
        average_views = sum(v["views"] for v in videos) / len(videos)
        best_video = top_videos[0]

        lines.append(
            f"Average views across analyzed uploads: "
            f"{number(average_views)}"
        )
        lines.append(
            f"Top recent performer: {best_video['title']}"
        )
        lines.append(
            f"Top recent video views: {number(best_video['views'])}"
        )

    lines += [
        "",
        "Report generated using public YouTube data.",
        "Recent-video rankings cover the latest 10 uploads, "
        "not the entire channel."
    ]

    return "\n".join(lines)


def number(value, decimals=0):
    try:
        return f"{float(value):,.{decimals}f}"
    except (TypeError, ValueError):
        return "Unavailable"


def read_youtube_zip(file_bytes):
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
        csv_names = {
            name.rsplit("/", 1)[-1].lower(): name
            for name in archive.namelist()
        }

        table_name = csv_names.get("table data.csv")

        if not table_name:
            raise ValueError("Couldn't find Table data.csv in the ZIP.")

        with archive.open(table_name) as raw:
            text = io.TextIOWrapper(
                raw, encoding="utf-8-sig", newline=""
            )
            rows = list(csv.DictReader(text))

    total = next(
        (
            row for row in rows
            if (row.get("Content") or "").strip().lower() == "total"
            or (row.get("Video title") or "").strip().lower() == "total"
        ),
        None
    )

    if not total:
        raise ValueError("Couldn't find the Total row in the report.")

    videos = [
        row for row in rows
        if row is not total and (row.get("Video title") or "").strip()
    ]

    def get_views(row):
        try:
            return float((row.get("Views") or "0").replace(",", "") or 0)
        except ValueError:
            return 0

    videos.sort(key=get_views, reverse=True)

    lines = [
        "JARVIS — YOUTUBE ANALYTICS",
        "Reporting period: based on your uploaded export",
        "",
        f"Views: {number(total.get('Views'))}",
        f"Subscribers gained: +{number(total.get('Subscribers'))}",
        f"Watch time: {number(total.get('Watch time (hours)'), 1)} hours",
        f"Estimated revenue: ${number(total.get('Estimated revenue (USD)'), 2)}",
        f"New viewers: {number(total.get('New viewers'))}",
        f"Returning viewers: {number(total.get('Returning viewers'))}",
        f"Thumbnail impressions: {number(total.get('Thumbnail impressions'))}",
        f"Thumbnail CTR: {number(total.get('Thumbnail click-through rate (%)'), 2)}%",
        "",
        "TOP VIDEOS BY VIEWS:"
    ]

    for index, row in enumerate(videos[:5], 1):
        title = (row.get("Video title") or "Untitled").strip()

        if len(title) > 85:
            title = title[:82] + "..."

        lines.append(
            f"{index}. {title}\n"
            f"   {number(row.get('Views'))} views | "
            f"+{number(row.get('Subscribers'))} subscribers"
        )

    lines += [
        "",
        "Note: Daily chart data is labeled New viewers, not daily views.",
        "These are reporting-period analytics, not current public totals."
    ]

    return "\n".join(lines)


def handle_document(message):
    document = message.get("document", {})
    filename = (document.get("file_name") or "").lower()

    if not filename.endswith(".zip"):
        send_message("Please send your YouTube Studio export as a ZIP file.")
        return None

    file_id = document.get("file_id")

    if not file_id:
        send_message("I couldn't access that attachment. Try sending it again.")
        return None

    send_message("Received your YouTube analytics ZIP. Reading it now...")

    file_info = telegram("getFile", {
        "file_id": file_id
    }).get("result", {})

    file_path = file_info.get("file_path")

    if not file_path:
        raise ValueError("Telegram did not provide a downloadable file path.")

    req = urllib.request.Request(FILE_API + file_path)

    with urllib.request.urlopen(req, timeout=45) as response:
        file_bytes = response.read()

    report = read_youtube_zip(file_bytes)
    send_message(report)

    return report


def ask_jarvis(question, chat_id):
    system_prompt = (
        "You are JARVIS, a personal AI assistant. "
        "Your personality is formal, composed, intelligent, and professional. "
        "Address the user as Sir. "
        "Be helpful, clear, and concise. "
        "Do not use unnecessary emojis or slang. "
        "Never pretend to have performed an action you did not perform. "
        "Never invent live information or personal analytics. "
        "If you do not know something, say so honestly. "
        "Do not show your internal reasoning. Give only the final answer."
    )

    messages = [{"role": "system", "content": system_prompt}]

    analytics = analytics_contexts.get(chat_id)

    if analytics:
        messages.append({
            "role": "system",
            "content": (
                "The user provided this YouTube analytics report. "
                "Use it as factual context. Do not confuse reporting-period "
                "totals with current public totals.\n\n" + analytics
            )
        })

    history = conversation_history.get(chat_id, [])
    messages.extend(history[-10:])
    messages.append({"role": "user", "content": question})

    payload = {
        "model": GROQ_MODEL,
        "messages": messages,
        "max_completion_tokens": 500
    }

    req = urllib.request.Request(
        GROQ_API,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "JARVIS/1.0"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            result = json.loads(response.read().decode())

        answer = (
            result.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
        )

        if not answer:
            return "I wasn't able to generate a response. Please try again."

        history.extend([
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer}
        ])

        conversation_history[chat_id] = history[-12:]

        return answer[:3900]

    except urllib.error.HTTPError as error:
        details = error.read().decode(errors="replace")
        print("Groq API error:", error.code, details[:1500])

        if error.code == 429:
            return "My AI service has reached its current usage limit. Please try again shortly."

        return "I encountered a problem with my AI service. Please try again."

    except Exception as error:
        print("AI error:", str(error))
        return "I couldn't process that request. Please try again."



def process_update(update):
    message = update.get("message", {})
    chat = message.get("chat", {})
    chat_id = str(chat.get("id", ""))

    if chat_id != CHAT_ID:
        print(f"Ignored chat {chat_id!r}, expected {CHAT_ID!r}", flush=True)
        return

    user_text = (message.get("text") or "").strip()

    if message.get("document"):
        report = handle_document(message)

        if report:
            analytics_contexts[chat_id] = report

        return

    if user_text.lower() in ["/start", "hello", "hi"]:
        send_message(
            "JARVIS systems are online. How may I assist you?",
            chat_id
        )

    elif user_text.lower() == "/status":
        send_message(
            "JARVIS Telegram connection: ONLINE.\n"
            "AI engine: Groq connected.",
            chat_id
        )

    elif user_text.lower() in ["/youtube", "/stats"] or any(
        word in user_text.lower() for word in [
            "subscribers", "subscriber count",
            "channel views", "youtube stats",
            "youtube statistics"
        ]
    ):
        try:
            report = get_youtube_stats()
            send_message(report, chat_id)
        except Exception as error:
            print("YouTube API error:", str(error))
            send_message(
                "I couldn't retrieve your YouTube statistics. Please try again.",
                chat_id
            )

    elif user_text.lower() == "/report":
        report = get_youtube_analytics_report()
        send_message(report, chat_id)

    elif user_text.lower() == "/help":
        send_message(
            "JARVIS COMMANDS\n\n"
            "/start - Start JARVIS\n"
            "/status - Check connection\n"
            "/youtube - Channel statistics\n"
            "/report - Detailed YouTube Analytics\n"
            "/help - Show commands\n\n"
            "You can also send me ordinary messages "
            "to speak with my AI assistant.",
            chat_id
        )

    elif user_text:
        answer = ask_jarvis(user_text, chat_id)
        send_message(answer, chat_id)


def get_youtube_analytics_report():
    from datetime import date, timedelta

    try:
        youtube = get_youtube_analytics_service()

        today = date.today()
        end_date = today - timedelta(days=1)
        start_date = end_date - timedelta(days=6)

        previous_end = start_date - timedelta(days=1)
        previous_start = previous_end - timedelta(days=6)

        metrics = (
            "views,estimatedMinutesWatched,averageViewDuration,"
            "subscribersGained,subscribersLost,estimatedRevenue,"
            "likes,comments,shares"
        )

        def get_report(start, end):
            return youtube.reports().query(
                ids="channel==MINE",
                startDate=start.isoformat(),
                endDate=end.isoformat(),
                metrics=metrics
            ).execute()

        current = get_report(start_date, end_date)
        previous = get_report(previous_start, previous_end)

        def values(report):
            rows = report.get("rows", [])
            if not rows:
                return [0] * 9
            return rows[0]

        current_values = values(current)
        previous_values = values(previous)

        labels = [
            "Views",
            "Minutes watched",
            "Average view duration (seconds)",
            "Subscribers gained",
            "Subscribers lost",
            "Estimated revenue",
            "Likes",
            "Comments",
            "Shares"
        ]

        lines = [
            "JARVIS — YOUTUBE ANALYTICS",
            "",
            f"REPORTING PERIOD: {start_date} to {end_date}",
            f"COMPARISON: {previous_start} to {previous_end}",
            "",
            "LAST 7 DAYS"
        ]

        for label, value in zip(labels, current_values):
            if label == "Estimated revenue":
                formatted = f"${float(value):,.2f}"
            elif label == "Average view duration (seconds)":
                formatted = f"{float(value):,.1f} seconds"
            else:
                formatted = number(value)

            lines.append(f"{label}: {formatted}")

        lines += ["", "PREVIOUS 7 DAYS", ""]

        for label, current_value, previous_value in zip(
            labels, current_values, previous_values
        ):
            difference = float(current_value) - float(previous_value)

            if label == "Estimated revenue":
                formatted = f"${difference:+,.2f}"
            elif label == "Average view duration (seconds)":
                formatted = f"{difference:+,.1f} seconds"
            else:
                formatted = f"{difference:+,.0f}"

            lines.append(f"{label}: {formatted} change")

        lines += [
            "",
            "Note: Analytics data can take 24–48 hours to update.",
            "Revenue is estimated, not finalized."
        ]

        return "\n".join(lines)

    except Exception as error:
        return f"YouTube Analytics error: {str(error)}"

@app.route("/net-test", methods=["GET"])
def net_test():
    import time
    results = []

    def step(name, func):
        outcome = {}

        def run():
            started = time.time()
            try:
                outcome["value"] = func()
                outcome["time"] = time.time() - started
            except Exception as error:
                outcome["error"] = repr(error)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(15)

        if worker.is_alive():
            results.append(f"{name}: STUCK (no answer after 15 seconds)")
        elif "error" in outcome:
            results.append(f"{name}: FAILED {outcome['error']}")
        else:
            results.append(f"{name}: OK in {outcome['time']:.1f}s ({outcome['value']})")

    step("1. DNS lookup", lambda: socket.gethostbyname("api.telegram.org"))

    def connect():
        s = socket.create_connection(("api.telegram.org", 443), timeout=8)
        s.close()
        return "connected"

    step("2. Connect to Telegram", connect)

    def fetch():
        with urllib.request.urlopen("https://api.telegram.org/", timeout=8) as r:
            return r.status

    step("3. HTTPS request", fetch)

    return "<br>".join(results)

@app.route("/", methods=["GET"])
def health():
    return jsonify({
        "status": "online",
        "assistant": "JARVIS"
    })

def process_update_background(update):
    try:
        print("JARVIS DEBUG: Background processing started.", flush=True)
        process_update(update)
        print("JARVIS DEBUG: Background processing completed.", flush=True)

    except Exception as error:
        print("Update processing error:", repr(error), flush=True)

        try:
            send_message(
                "I encountered an error processing that request. Please try again."
            )
        except Exception as send_error:
            print("Telegram reply error:", repr(send_error), flush=True)


@app.route("/telegram-webhook", methods=["POST"])
def telegram_webhook():
    print("JARVIS DEBUG: Webhook request received.", flush=True)

    if WEBHOOK_SECRET:
        supplied_secret = request.headers.get(
            "X-Telegram-Bot-Api-Secret-Token", ""
        )

        if supplied_secret != WEBHOOK_SECRET:
            print("JARVIS DEBUG: Webhook secret rejected.", flush=True)
            abort(403)

    print("JARVIS DEBUG: Webhook secret accepted.", flush=True)

    update = request.get_json(silent=True) or {}
    update_id = update.get("update_id")

    if update_id is not None:
        if update_id in processed_updates:
            print("JARVIS DEBUG: Duplicate update ignored.", flush=True)
            return jsonify({"ok": True})

        processed_updates.add(update_id)

        if len(processed_updates) > 1000:
            processed_updates.clear()
            processed_updates.add(update_id)

    threading.Thread(
        target=process_update_background,
        args=(update,),
        daemon=True
    ).start()

    return jsonify({"ok": True})

@app.route("/send-test", methods=["GET"])
def send_test():
    try:
        send_message("Test message from the server.")
        return "Sent OK"
    except Exception as error:
        print("SEND TEST ERROR:", repr(error), flush=True)
        return "Error: " + repr(error), 500

@app.route("/telegram-test", methods=["GET"])
def telegram_test():
    try:
        req = urllib.request.Request(
            "https://api.telegram.org/",
            method="GET"
        )

        with urllib.request.urlopen(req, timeout=10) as response:
            return jsonify({
                "connection": "success",
                "status": response.status
            })

    except Exception as error:
        print("TELEGRAM CONNECTION TEST:", repr(error), flush=True)
        return jsonify({
            "connection": "failed",
            "error": repr(error)
        }), 500

@app.route("/voice-chat", methods=["POST"])
def voice_chat():
    data = request.get_json(silent=True) or {}

    message = str(data.get("message", "")).strip()
    session_id = str(data.get("session_id", "")).strip()

    if not message:
        return jsonify({"error": "No message provided."}), 400

    if not session_id or len(session_id) > 80:
        return jsonify({"error": "Invalid session."}), 400

    if not all(c.isalnum() or c in "-_" for c in session_id):
        return jsonify({"error": "Invalid session."}), 400

    voice_chat_id = "voice_" + session_id

    try:
        print("VOICE DEBUG: Received message. Calling JARVIS AI.", flush=True)
        answer = ask_jarvis(message, voice_chat_id)
        print("VOICE DEBUG: JARVIS AI returned a response.", flush=True)

        return jsonify({"reply": answer})

    except Exception as error:
        print("Voice chat error:", repr(error), flush=True)
        return jsonify({
            "error": "JARVIS encountered a problem. Please try again."
        }), 500
