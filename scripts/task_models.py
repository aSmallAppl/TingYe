"""Task-specific model choices. Endpoints and credentials always come from the API profiles."""
from urllib.parse import urlsplit

from api_profile import load_encrypted, save_encrypted, load_profile, save_profile, write_ciphertext
from learning import validate_service

FLASH = "deepseek/deepseek-v4.1-flash-1214"
LUNA = "openai/gpt-6-luna"
HELIUM = "google/gemini-4-helium"
NAMES = {FLASH: "DeepSeek Flash 1214", LUNA: "GPT-6 Luna", HELIUM: "Gemini 4 Helium",
         "qwen/qwen3.8-flash": "Qwen3.8 Flash", "anthropic/claude-haiku-5.5": "Claude Haiku 5.5"}
TASKS = {"read": "阅读选义", "game": "字幕选义", "text": "文字问答", "image": "图片问答"}
RECOMMENDED = dict(read=LUNA, game=FLASH, text=FLASH, image=FLASH)
FILE = "task-models.dpapi"


def ofox(endpoint):
    try:
        return urlsplit(endpoint).hostname in ("api.ofox.io", "api.ofox.ai")
    except ValueError:
        return False


def load_tasks(folder):
    try:
        settings = load_encrypted(folder / FILE)
    except FileNotFoundError:
        return {}
    if not isinstance(settings, dict) or not isinstance(settings.get("models"), dict):
        raise ValueError("分任务模型设置无效")
    return settings


def save_tasks(folder, text_url, image_url, models, fast_game):
    for task, name in models.items():
        if task not in TASKS or not isinstance(name, str) or len(name) > 200 or any(c.isspace() for c in name):
            raise ValueError("请检查模型 ID，不能包含空格或换行。")
    save_encrypted(folder / FILE, dict(text_url=text_url, image_url=image_url or text_url,
                                       models=models, fast_game=bool(fast_game)))


def save_settings(folder, text, vision, models, fast_game):
    """Keep the legacy readers compatible. Roll back ciphertext if any part of a save fails."""
    for config in (text, vision):
        if config:
            validate_service(*config)
    main, image, tasks = (folder / name for name in ("explanation.dpapi", "vision.dpapi", FILE))
    original = {path: path.read_bytes() if path.exists() else None for path in (main, image, tasks)}
    written = []
    try:
        for path, config in ((main, text), (image, vision)):
            if config:
                save_profile(path, config)
            else:
                path.unlink(missing_ok=True)
            written.append(path)
        if text or vision:
            save_tasks(folder, text[0] if text else "", vision[0] if vision else "", models, fast_game)
        else:
            tasks.unlink(missing_ok=True)
    except (OSError, ValueError):
        for path in reversed(written):
            if original[path] is None:
                path.unlink(missing_ok=True)
            else:
                write_ciphertext(path, original[path])
        raise


def options(config, settings, task):
    endpoint, base, _ = config
    bound = settings.get("image_url" if task == "image" else "text_url") == endpoint
    default = (settings["models"].get(task) if bound else None) or base
    available = dict(NAMES) if ofox(endpoint) else {}
    for name in (default, base):
        available.setdefault(name, name)
    return dict(default=default, choices=available)


def select(config, settings, task, temporary=""):
    menu = options(config, settings, task)
    if not isinstance(temporary, str) or (temporary and temporary not in menu["choices"]):
        raise ValueError("模型不在此接口的可选范围内，请重新选择。")
    return config[0], temporary or menu["default"], config[2]


def chat_options(folder):
    try:
        settings = load_tasks(folder)
    except (OSError, ValueError):
        return {}
    result = {}
    for task, file in (("text", "explanation.dpapi"), ("image", "vision.dpapi")):
        try:
            path = folder / file
            if task == "image" and not path.exists():
                path = folder / "explanation.dpapi"
            result[task] = options(load_profile(path), settings, task)
        except (OSError, ValueError):
            pass
    return result
