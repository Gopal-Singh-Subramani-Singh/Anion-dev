import mss
import mss.tools
import base64
import os
import io
from PIL import Image

def capture_screen_base64() -> str:
    """Captures the primary monitor and returns it as a base64 encoded JPEG string."""
    with mss.mss() as sct:
        monitor = sct.monitors[1]  # primary monitor
        sct_img = sct.grab(monitor)
        
        # Convert raw pixels to PIL Image
        img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
        
        # Resize to smaller dimensions to prevent massive payloads and API timeouts
        img.thumbnail((1024, 1024))
        
        # Save to bytes buffer
        buffer = io.BytesIO()
        # Compress it a bit so we don't send massive payloads to the free API
        img.save(buffer, format="JPEG", quality=75) 
        
        return base64.b64encode(buffer.getvalue()).decode('utf-8')

def ask_vision_api(prompt: str) -> str:
    """Captures the screen and asks the ollamafreeapi to analyze it."""
    # Use local URL directly to guarantee privacy
    url = "http://127.0.0.1:11434/api/generate"
    payload = {
        "model": "llava:7b",
        "prompt": prompt,
        "images": [capture_screen_base64()],
        "stream": False,
        "options": {"num_predict": 300}
    }
    
    import json
    import urllib.request
    import urllib.error

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    
    try:
        with urllib.request.urlopen(req, timeout=120.0) as r:
            resp_bytes = r.read()
            data = json.loads(resp_bytes.decode("utf-8", errors="replace"))
            return (data.get("response") or "").strip()
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", errors="replace").strip()
        except:
            detail = ""
        return f"[Vision API Error] HTTP {e.code}: {detail or str(e)}\n(Note: do you have 'llava:7b' pulled locally?)"
    except urllib.error.URLError as e:
        return f"[Vision API Error] Local Ollama unreachable ({str(e)})"
    except Exception as e:
        return f"[Vision API Error] {type(e).__name__}: {str(e)}"

if __name__ == "__main__":
    print(ask_vision_api("What is on my screen right now?"))
