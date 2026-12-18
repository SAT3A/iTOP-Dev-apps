"""Amazon Bedrock connectivity check. Run from backend:  python -m app.cli.check_bedrock

Reads backend/.env: BEDROCK_REGION, BEDROCK_MODEL_IDS (comma separated), and either AWS_BEARER_TOKEN_BEDROCK
or AWS_PROFILE / the normal AWS credential chain. Sends one tiny request to EVERY listed model and prints the result.
It never prints the API key.
"""
import os
import re
import sys
import time

from app.envfile import load_env

load_env()

HINTS = {
    "AccessDeniedException": "Izin kurang (bedrock:InvokeModel), atau akses ke model belum diberikan di akun ini.",
    "ValidationException": "Model ID salah, model butuh inference profile di region ini, atau parameter ditolak model.",
    "ResourceNotFoundException": "Model atau inference profile tidak ditemukan di region ini.",
    "ThrottlingException": "Terkena batas kecepatan atau kuota. Coba lagi sebentar.",
    "ServiceQuotaExceededException": "Kuota akun habis.",
    "ExpiredTokenException": "Kredensial atau key sudah kedaluwarsa.",
    "UnrecognizedClientException": "Key atau kredensial tidak dikenali. Periksa nilainya dan region-nya.",
}


def model_ids():
    raw = os.getenv("BEDROCK_MODEL_IDS") or os.getenv("BEDROCK_MODEL_ID") or ""
    return [item.strip() for item in raw.split(",") if item.strip()]


def main():
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        print("boto3 belum terpasang. Jalankan: python -m pip install -r requirements.txt")
        return 1

    region = os.getenv("BEDROCK_REGION", "").strip()
    models = model_ids()
    uses_key = bool(os.getenv("AWS_BEARER_TOKEN_BEDROCK", "").strip())
    profile = os.getenv("AWS_PROFILE", "").strip()
    version = [int(part) for part in re.findall(r"\d+", boto3.__version__)[:2]]
    print(f"boto3       : {boto3.__version__}")
    print(f"region      : {region or '(kosong)'}")
    print(f"model       : {len(models)} terdaftar")
    if uses_key:
        print("autentikasi : API key (AWS_BEARER_TOKEN_BEDROCK terisi)")
    else:
        print(f"autentikasi : credential chain AWS (profil: {profile or 'default'})")
    if not region or not models:
        print("Isi BEDROCK_REGION dan BEDROCK_MODEL_IDS di backend\\.env lalu jalankan lagi.")
        return 1
    if uses_key and version < [1, 39]:
        print("API key lewat variabel lingkungan butuh boto3 1.39.0 atau lebih baru. Jalankan: python -m pip install -U boto3")
        return 1

    client = boto3.client("bedrock-runtime", region_name=region,
                          config=Config(connect_timeout=10, read_timeout=60, retries={"max_attempts": 1}))
    failures = 0
    for model in models:
        started = time.time()
        try:
            response = client.converse(
                modelId=model,
                messages=[{"role": "user", "content": [{"text": "Balas hanya dengan satu kata: OK"}]}],
                inferenceConfig={"maxTokens": 20},
            )
        except ClientError as error:
            failures += 1
            code = error.response.get("Error", {}).get("Code", "?")
            message = error.response.get("Error", {}).get("Message", "")
            print(f"\n[GAGAL] {model}\n  {code}: {message[:300]}\n  Kemungkinan: {HINTS.get(code, 'lihat pesan di atas.')}")
            continue
        except BotoCoreError as error:
            failures += 1
            print(f"\n[GAGAL] {model}\n  jaringan atau konfigurasi: {type(error).__name__}")
            continue
        blocks = response.get("output", {}).get("message", {}).get("content", [])
        reply = "".join(block.get("text", "") for block in blocks).strip()
        usage = response.get("usage", {})
        print(f"\n[OK] {model}\n  {time.time() - started:.1f} detik, balasan {reply[:40]!r}, "
              f"token masuk {usage.get('inputTokens')} keluar {usage.get('outputTokens')}, stop {response.get('stopReason')}")
    print(f"\n{len(models) - failures} dari {len(models)} model berhasil")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
