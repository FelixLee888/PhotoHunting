#!/usr/bin/env python3
"""Loopback-only, offline Qwen query planner; independent of photo analysis."""
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "mlx-community/Qwen3-1.7B-4bit"
SYSTEM = '''Translate a photo-library search into JSON only, with exactly these keys:
{"subject_query":"","location":null,"media_type":null,"date_from":null,"date_to":null}
subject_query is a short English description of the requested visible subjects/activities, without places, dates, or words like photos/show me. Preserve requested colors and appearance in subject_query: "cats in black color" means "black cat", with location null. Ignore filler such as all, color and coloured. location is the requested country, continent, city, or place, otherwise null. media_type is "image" for photos/pictures, "video" for videos, otherwise null. Dates use YYYY-MM-DD or null. Resolve relative dates using today. Use prior context ONLY for follow-ups such as "only 2024", "what about dogs", "now in Japan"; replace only the changed filters. A new complete request replaces context. Do not invent a place or subject. Never output SQL, explanations, markdown or thinking.
Examples: "show me cat photos in Cuba" -> {"subject_query":"cat","location":"Cuba","media_type":"image","date_from":null,"date_to":null}
"show me diving photos in Asia" -> {"subject_query":"diving","location":"Asia","media_type":"image","date_from":null,"date_to":null}'''


def main():
    import mlx.core as mx
    from mlx_lm import load, generate
    from mlx_lm.sample_utils import make_sampler
    model, tokenizer = load(MODEL)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Search text stays out of logs.

        def reply(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(200 if self.path == "/health" else 404, {"ready": True, "model": MODEL})

        def do_POST(self):
            if self.path != "/interpret":
                return self.reply(404, {"error": "Not found"})
            # Reject browser-origin requests; only the backend calls this service.
            if self.headers.get("Origin") or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.reply(403, {"error": "Backend requests only"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 8192:
                    return self.reply(413, {"error": "Invalid request size"})
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict) or not isinstance(data.get("query"), str) or len(data["query"]) > 1000:
                    return self.reply(400, {"error": "Invalid query"})
                if not lock.acquire(timeout=1):
                    return self.reply(503, {"error": "Busy"})
                try:
                    prompt = tokenizer.apply_chat_template([
                        {"role": "system", "content": SYSTEM},
                        {"role": "user", "content": json.dumps(data)},
                    ], tokenize=False, add_generation_prompt=True, enable_thinking=False)
                    output = generate(model, tokenizer, prompt=prompt, max_tokens=256, sampler=make_sampler(temp=0))
                    mx.clear_cache()
                finally:
                    lock.release()
                self.reply(200, {"output": output})
            except (ValueError, TypeError):
                self.reply(400, {"error": "Invalid JSON"})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                logging.exception("Local search inference failed")
                self.reply(503, {"error": "Inference unavailable"})

    print(f"Local search ready: {MODEL}, loopback port 8001", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8001), Handler).serve_forever()


if __name__ == "__main__":
    main()
