
import requests

BASE_URL = "https://script-flame-smokeless.ngrok-free.dev/v1"
API_KEY = "sE4NVkd2xqqR3gq-NflMsoKX9jPc1FPkoFFTNHTCZBY"

response = requests.post(
    BASE_URL + "/chat/completions",
    headers={"Authorization": f"Bearer {API_KEY}"},
    json={
        "model": "qwen3-14b",
        "messages": [
            {"role": "user", "content": "Say hello"}
        ],
        "max_tokens": 50,
    },
    timeout=180,
)

print("HTTP:", response.status_code)
print(response.text)
