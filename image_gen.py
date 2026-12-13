"""
Image generation client for LuminariaSUD.

Optional module: if image_gen_config.json has enabled=false, nothing is generated.
Uses A1111-compatible API (txt2img endpoint).
"""
import json
import os
import urllib.request
import urllib.parse
from pathlib import Path

CONFIG_FILE = Path("data/image_gen_config.json")
CACHE_DIR = Path("state/images")


def load_config():
    """Load image generation config. Returns None if disabled or missing."""
    if not CONFIG_FILE.exists():
        return None
    try:
        with open(CONFIG_FILE) as f:
            cfg = json.load(f)
        if not cfg.get("enabled", False):
            return None
        return cfg
    except Exception:
        return None


def generate_image(prompt, negative_prompt="", resolution=(512, 512), steps=20, cfg_scale=7.0):
    """
    Generate an image via A1111-compatible API.
    
    Returns:
        dict: {"success": bool, "image_path": str or None, "error": str or None}
    """
    cfg = load_config()
    if not cfg:
        return {"success": False, "error": "Image generation is disabled."}
    
    api_url = cfg.get("api_url", "http://127.0.0.1:7860")
    txt2img_url = f"{api_url}/sdapi/v1/txt2img"
    
    payload = {
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "steps": steps,
        "cfg_scale": cfg_scale,
        "width": resolution[0],
        "height": resolution[1],
    }
    
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            txt2img_url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        
        # A1111 returns base64-encoded images in "images" array
        images_b64 = result.get("images", [])
        if not images_b64:
            return {"success": False, "error": "No images returned from API."}
        
        # Decode and save the first image
        import base64
        img_data = base64.b64decode(images_b64[0])
        
        # Ensure cache directory exists
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        
        # Save with a deterministic name based on prompt hash
        import hashlib
        prompt_hash = hashlib.md5(prompt.encode()).hexdigest()[:12]
        img_path = CACHE_DIR / f"{prompt_hash}.png"
        with open(img_path, "wb") as f:
            f.write(img_data)
        
        return {"success": True, "image_path": str(img_path)}
    
    except Exception as e:
        return {"success": False, "error": f"Image generation failed: {str(e)}"}


def get_cached_image(prompt):
    """Check if an image is already cached for this prompt."""
    import hashlib
    prompt_hash = hashlib.md5(prompt.encode()).hexdigest()[:12]
    img_path = CACHE_DIR / f"{prompt_hash}.png"
    if img_path.exists():
        return str(img_path)
    return None


# ---- v0.8.7: room/floor-keyed background cache ----
# Backgrounds are keyed by ROOM (town/overworld) or by DEPTH (dungeon floors,
# where one image per level is enough - the web viewport blocks most of the
# frame anyway). The index maps a key ("room:-1_1_0" or "floor:-3") to the
# cached image filename. This is what makes a background "stick": generate once
# per room/floor, reuse on every revisit, no per-visit LLM prompt regeneration.
BG_INDEX_FILE = CACHE_DIR / "bg_index.json"


def _load_bg_index():
    if BG_INDEX_FILE.exists():
        try:
            with open(BG_INDEX_FILE) as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_bg_index(index):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(BG_INDEX_FILE, "w") as f:
        json.dump(index, f, indent=1)


def get_cached_background(key):
    """Return the cached image path for a background key, or None."""
    index = _load_bg_index()
    fname = index.get(key)
    if fname:
        path = CACHE_DIR / fname
        if path.exists():
            return str(path)
    return None


def set_cached_background(key, image_path):
    """Record that a background key now maps to a generated image file.
    Copies the generated image to a stable name so the prompt-hash cache and
    the background index don't fight over the same file."""
    import shutil
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # Stable filename derived from the key (safe for a filename).
    safe = key.replace(":", "_").replace("/", "_")
    dest = CACHE_DIR / f"bg_{safe}.png"
    src = Path(image_path)
    if src.exists() and src != dest:
        shutil.copyfile(src, dest)
    index = _load_bg_index()
    index[key] = dest.name
    _save_bg_index(index)
    return str(dest)


def clear_background(key):
    """v0.8.7: drop a single background key from the index and delete its file.
    Used when the player regenerates or clears a background, so the old image
    is not restored on the next room entry."""
    index = _load_bg_index()
    fname = index.pop(key, None)
    _save_bg_index(index)
    if fname:
        path = CACHE_DIR / fname
        try:
            if path.exists():
                path.unlink()
        except Exception:
            pass
    return True


def clear_cache():
    """Clear all cached images."""
    import shutil
    if CACHE_DIR.exists():
        shutil.rmtree(CACHE_DIR)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
