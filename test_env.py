
import os
from dotenv import load_dotenv

load_dotenv(override=True)

# Load all keys
api_keys = os.getenv("API_KEYS", "").split(",")
gemini_keys = os.getenv("GEMINI_KEYS", "").split(",")

api_keys = [k.strip() for k in api_keys if k.strip()]
gemini_keys = [k.strip() for k in gemini_keys if k.strip()]

# Print ALL OpenRouter keys
print("\n========== OPENROUTER KEYS ==========")
for i, key in enumerate(api_keys, 1):
    print(f"{i}. {key}")

# Print ALL Gemini keys
print("\n========== GEMINI KEYS ==========")
for i, key in enumerate(gemini_keys, 1):
    print(f"{i}. {key}")

print("\n========== SUMMARY ==========")
print("Total OpenRouter keys:", len(api_keys))
print("Total Gemini keys:", len(gemini_keys))
