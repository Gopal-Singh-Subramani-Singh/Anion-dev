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
        
        # Save to bytes buffer
        buffer = io.BytesIO()
        # Compress it a bit so we don't send massive payloads to the free API
        img.save(buffer, format="JPEG", quality=75) 
        
        return base64.b64encode(buffer.getvalue()).decode('utf-8')

def ask_vision_api(prompt: str) -> str:
    """Captures the screen and asks the ollamafreeapi to analyze it."""
    try:
        from ollamafreeapi import OllamaFreeAPI
    except ImportError:
        return "[Error] ollamafreeapi is not installed. Run: pip install ollamafreeapi"

    try:
        b64_image = capture_screen_base64()
    except Exception as e:
        return f"[Error] Failed to capture screen: {e}"

    client = OllamaFreeAPI()
    
    # Use a solid vision model if available in ollamafreeapi, or fallback
    # The standard ollama python client (which ollamafreeapi wraps) supports `images` in chat
    try:
        response = client.chat(
            model_name="llava:7b",  # Typical vision model 
            prompt=prompt,
            images=[b64_image]
        )
        return response
    except Exception as e:
        return f"[Vision API Error] {e}\n(Note: Does ollamafreeapi support 'llava:7b'?)"

if __name__ == "__main__":
    print(ask_vision_api("What is on my screen right now?"))
