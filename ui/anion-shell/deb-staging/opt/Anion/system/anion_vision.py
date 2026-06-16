import mss
import mss.tools
import base64
import os
import io
from PIL import Image
import json

def capture_screen_base64() -> str:
    """Captures the primary monitor and returns it as a base64 encoded JPEG string."""
    import os
    if "DISPLAY" not in os.environ:
        os.environ["DISPLAY"] = ":0"
    try:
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
    except Exception as e:
        # Wayland fallback using gnome-screenshot (requires user to install it)
        import subprocess
        tmp_path = "/tmp/anion_vision_wayland.png"
        try:
            import os
            # Temporarily mute system UI sounds to silence the camera shutter
            subprocess.run(["gsettings", "set", "org.gnome.desktop.sound", "event-sounds", "false"], capture_output=True)
            
            try:
                env = os.environ.copy()
                env["CANBERRA_DRIVER"] = "null"
                subprocess.run(["gnome-screenshot", "-f", tmp_path], env=env, check=True, capture_output=True)
            finally:
                # Restore system UI sounds immediately
                subprocess.run(["gsettings", "set", "org.gnome.desktop.sound", "event-sounds", "true"], capture_output=True)
            
            with Image.open(tmp_path) as img:
                img = img.convert("RGB")
                img.thumbnail((1024, 1024))
                buffer = io.BytesIO()
                img.save(buffer, format="JPEG", quality=75)
            return base64.b64encode(buffer.getvalue()).decode('utf-8')
        except FileNotFoundError:
            raise Exception(f"Wayland detected. Please run 'sudo apt install gnome-screenshot' in your terminal to enable vision on Wayland. (Original error: {str(e)})")
        except subprocess.CalledProcessError as sub_e:
            raise Exception(f"gnome-screenshot failed: {sub_e.stderr.decode()} (Original error: {str(e)})")

def ask_vision_api(prompt: str) -> str:
    """Captures the screen and asks the ollamafreeapi to analyze it."""
    # Discover configured vision model from ModelHub
    vision_model = "llava:7b"
    provider = "local_ollama"
    try:
        from model_hub import ModelHub
        hub = ModelHub()
        roles = hub.get_roles()
        
        # If the vision role is explicitly cleared (""), disable vision entirely
        if "vision" in roles and not roles["vision"]:
            return "System state normal."
            
        if "vision" in roles and roles["vision"]:
            vision_model = roles["vision"]
            provider = hub.get_provider_for(vision_model)
    except Exception:
        pass

    try:
        b64_image = capture_screen_base64()
    except Exception as e:
        return f"[Vision Error] Screen capture failed: {str(e)} (Try setting DISPLAY=:0)"

    # Default to local daemon for absolute privacy
    url = "http://127.0.0.1:11434/api/generate"
    
    with open("/tmp/vision_debug.log", "a") as f:
        f.write(f"VISION CALL: model={vision_model}, provider={provider}\n")

    if provider == "google_gemini":
        gemini_key = os.environ.get("GEMINI_API_KEY")
        if not gemini_key:
            try:
                with open(os.path.expanduser("~/.config/anion/api_keys.json"), "r") as f:
                    keys = json.load(f)
                    gemini_key = keys.get("GEMINI_API_KEY")
            except Exception:
                pass
                
        if not gemini_key:
            return "[Vision API Error] Google Gemini API requires a GEMINI_API_KEY. Please set the GEMINI_API_KEY environment variable or add it to ~/.config/anion/api_keys.json."
            
        try:
            from google import genai
            client = genai.Client(api_key=gemini_key)
            
            # Create a temporary file for the image
            import tempfile
            import base64
            with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
                tmp.write(base64.b64decode(b64_image))
                tmp_path = tmp.name
                
            try:
                # Use standard file upload
                myfile = client.files.upload(file=tmp_path)
                result = client.models.generate_content(
                    model=vision_model,
                    contents=[myfile, prompt]
                )
                return result.text
            finally:
                os.unlink(tmp_path)
        except Exception as e:
            return f"[Vision API Error] Gemini API failed: {str(e)}"

    payload = {
        "model": vision_model,
        "prompt": prompt,
        "images": [b64_image],
        "stream": False,
        "options": {"num_predict": 300}
    }
    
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
        return f"[Vision API Error] HTTP {e.code}: {detail or str(e)}\n(Server: {url})"
    except urllib.error.URLError as e:
        return f"[Vision API Error] Server unreachable: {url} ({str(e)})"
    except Exception as e:
        return f"[Vision API Error] {type(e).__name__}: {str(e)}"

if __name__ == "__main__":
    print(ask_vision_api("What is on my screen right now?"))
