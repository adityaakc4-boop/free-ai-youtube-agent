import os, json, re, subprocess, tempfile, shutil, time
from pathlib import Path
from datetime import datetime, timezone
from io import BytesIO

import requests
from PIL import Image, ImageDraw, ImageFont
from gtts import gTTS
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
API_KEY = os.getenv("GEMINI_API_KEY")
DAILY_SHORTS = int(os.getenv("DAILY_SHORTS", "3"))
DAILY_LONGS = int(os.getenv("DAILY_LONGS", "2"))
LANG = os.getenv("VOICE_LANGUAGE", "en")
PRIVACY = os.getenv("VIDEO_PRIVACY", "public")

def get_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/Library/Fonts/Arial.ttf"
    ]
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def generate_content(kind, index):
    if API_KEY:
        prompt = f"""
Create one original, useful motivational YouTube video package in English.
Format: {"vertical YouTube Short, 35-50 seconds" if kind == "short" else "YouTube video, about 3-4 minutes"}.
Theme: discipline, consistency, learning, resilience, patience, or goal-setting.
Avoid fake quotes, claims about real people, medical/financial promises, and copyrighted lyrics.
Make it specific and practical, not generic repetition.
Return ONLY valid JSON with keys: title, description, narration, scenes.
scenes must be an array of 5 to 8 short visual text captions.
Narration should be original and fit the requested duration.
Do not include markdown fences.
Video number: {index}.
"""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={API_KEY}"
        response = requests.post(url, json={"contents":[{"parts":[{"text":prompt}]}],
            "generationConfig":{"temperature":0.85, "responseMimeType":"application/json"}}, timeout=90)
        response.raise_for_status()
        raw = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        data = json.loads(raw)
        if not all(k in data for k in ("title","description","narration","scenes")):
            raise ValueError("Gemini response is missing required fields")
        return data

    # Offline fallback: original starter copy, varied by theme.
    themes = [
        ("Start Before You Feel Ready", "You do not need perfect confidence to begin. Choose one small task, give it your full attention, and finish it. Progress grows when you keep promises to yourself. Start with what you have, learn as you go, and let today's effort make tomorrow easier."),
        ("Consistency Beats Intensity", "Big changes are rarely built in one dramatic moment. They come from small actions repeated with care. Read a page, practise a skill, take the next step, and return tomorrow. A steady routine can carry you further than a burst of motivation that disappears."),
        ("Make Your Future Self Proud", "The choices you make today are building the options you will have tomorrow. You do not have to do everything at once. Pick one meaningful goal, remove one distraction, and make a little progress. Small steps count when you keep taking them."),
        ("Keep Learning, Keep Growing", "A difficult moment can be a lesson, not a final judgment. Notice what worked, adjust what did not, and try again with a better plan. Growth comes from curiosity, patience, and the willingness to practise."),
        ("Focus on the Next Step", "When a goal feels far away, bring your attention back to the next useful action. You can plan the whole journey, but you only move forward one step at a time. Make that step clear, manageable, and meaningful.")
    ]
    title, narration = themes[(index-1) % len(themes)]
    return {"title": title if kind=="short" else title+" | Motivational Talk",
            "description": narration + "\n\nOriginal motivational content created with an AI-assisted workflow.",
            "narration": narration if kind=="short" else (narration + " ")*4,
            "scenes": [title, "Choose one small step", "Give it your attention", "Learn as you go", "Return tomorrow", "Progress is built daily"]}

def wrap_text(draw, text, font, max_width):
    words = str(text).split()
    lines, current = [], ""
    for word in words:
        test = (current + " " + word).strip()
        if draw.textbbox((0,0), test, font=font)[2] <= max_width:
            current = test
        else:
            if current: lines.append(current)
            current = word
    if current: lines.append(current)
    return lines

def make_slide(text, path, width, height, slide_no):
    # Clean, original typographic background; no stock footage or unlicensed media.
    img = Image.new("RGB", (width, height))
    px = img.load()
    for y in range(height):
        t = y / max(1, height-1)
        c = (int(15+18*t), int(25+20*t), int(55+45*t))
        for x in range(width):
            px[x,y] = c
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((int(width*.07), int(height*.12), int(width*.93), int(height*.88)),
                           radius=35, outline=(105,150,210), width=3)
    font = get_font(max(30, width//18), True)
    lines = wrap_text(draw, text, font, int(width*.76))
    line_h = font.size + 18
    y = (height - len(lines)*line_h)//2
    for line in lines:
        bbox = draw.textbbox((0,0), line, font=font)
        x = (width-(bbox[2]-bbox[0]))//2
        draw.text((x+2,y+3), line, font=font, fill=(0,0,0))
        draw.text((x,y), line, font=font, fill=(255,255,255))
        y += line_h
    footer = "ONE STEP AT A TIME"
    ff = get_font(max(16,width//55), False)
    draw.text((width//2, int(height*.93)), footer, font=ff, fill=(190,210,235), anchor="mm")
    img.save(path, quality=92)

def run_ffmpeg(image, audio, output, width, height, duration):
    cmd = ["ffmpeg","-y","-loop","1","-i",str(image),"-i",str(audio),
           "-t",str(duration),"-vf",f"scale={width}:{height},format=yuv420p",
           "-c:v","libx264","-preset","ultrafast","-r","24","-c:a","aac",
           "-b:a","128k","-shortest",str(output)]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

def make_video(data, kind, sequence):
    width,height = (720,1280) if kind=="short" else (1280,720)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        audio = td/"voice.mp3"
        gTTS(text=data["narration"], lang=LANG, slow=False).save(str(audio))
        # Divide narration duration across caption cards; ffprobe reads actual audio length.
        probe = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration",
                                "-of","default=noprint_wrappers=1:nokey=1",str(audio)],
                               capture_output=True,text=True,check=True)
        duration = max(8.0,float(probe.stdout.strip()))
        scenes = data.get("scenes") or [data["title"]]
        scene_duration = duration / len(scenes)
        clips=[]
        for i, caption in enumerate(scenes):
            image = td/f"slide_{i}.jpg"
            clip = td/f"clip_{i}.mp4"
            make_slide(caption, image, width, height, i)
            # Each card gets the matching segment of the narration audio.
            start=i*scene_duration
            seg=td/f"audio_{i}.mp3"
            subprocess.run(["ffmpeg","-y","-i",str(audio),"-ss",str(start),"-t",str(scene_duration),
                            "-acodec","copy",str(seg)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            run_ffmpeg(image,seg,clip,width,height,scene_duration+0.2)
            clips.append(clip)
        listfile=td/"clips.txt"
        listfile.write_text("".join(f"file '{p.as_posix()}'\n" for p in clips))
        out=OUT/f"{datetime.now(timezone.utc).strftime('%Y%m%d')}_{kind}_{sequence}.mp4"
        subprocess.run(["ffmpeg","-y","-f","concat","-safe","0","-i",str(listfile),"-c","copy",str(out)],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        return out

def youtube_client():
    raw=os.getenv("YOUTUBE_TOKEN_JSON")
    if not raw:
        raise RuntimeError("Missing YOUTUBE_TOKEN_JSON secret. Follow README OAuth setup.")
    token=json.loads(raw)
    creds=Credentials.from_authorized_user_info(token,SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("youtube","v3",credentials=creds)

def upload(path, data, kind):
    yt=youtube_client()
    title=data["title"][:100]
    description=(data.get("description","")+"\n\n#motivation #growth #mindset")[:5000]
    body={"snippet":{"title":title,"description":description,
                     "tags":["motivation","personal growth","discipline","mindset"],
                     "categoryId":"22"},
          "status":{"privacyStatus":PRIVACY, "selfDeclaredMadeForKids":False}}
    media=MediaFileUpload(str(path),mimetype="video/mp4",resumable=True)
    request=yt.videos().insert(part="snippet,status",body=body,media_body=media)
    response=None
    while response is None:
        status,response=request.next_chunk()
        if status: print(f"Upload progress: {int(status.progress()*100)}%")
    print("Uploaded:", "https://youtu.be/"+response["id"])

def main():
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise RuntimeError("FFmpeg and ffprobe must be installed.")
    if PRIVACY not in ("public","unlisted","private"):
        raise ValueError("VIDEO_PRIVACY must be public, unlisted, or private")
    total=DAILY_SHORTS+DAILY_LONGS
    print(f"Creating {DAILY_SHORTS} Shorts and {DAILY_LONGS} long videos.")
    n=0
    for kind,count in (("short",DAILY_SHORTS),("long",DAILY_LONGS)):
        for i in range(1,count+1):
            n+=1
            print(f"Generating {n}/{total}: {kind} {i}")
            data=generate_content(kind,n)
            video=make_video(data,kind,i)
            upload(video,data,kind)
            time.sleep(3)

if __name__=="__main__":
    main()