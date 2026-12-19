"""Small user store for the frontend login.

Users live in MongoDB when it answers. If it does not, they stay in memory
for the life of the process, so the app still works on a free host.

Passwords are never stored as plain text. Each password gets a random salt
and a PBKDF2 hash.
"""

import base64
import hashlib
import hmac
import os
import secrets
import time

from env_path import load_env

load_env()

SECRET = (
    os.getenv("AUTH_SECRET")
    or os.getenv("SESSION_SECRET")
    or os.getenv("JWT_SECRET")
    or ""
)

if not SECRET:
    # No fixed secret set: make a random one for this run. Tokens stop
    # working after a restart, but no one can guess the signing key.
    SECRET = secrets.token_hex(32)
    print("⚠️ AUTH_SECRET is not set. Using a random secret for this run.")

_memory_users = {}
_mongo_ready = None


def _collection():
    """Return the users collection, or None when MongoDB is not usable."""
    global _mongo_ready

    if _mongo_ready is False:
        return None

    try:
        # Reuse the Mongo client that vector_service already keeps open.
        import vector_service

        if vector_service._mongo_client is None:
            from pymongo import MongoClient

            uri = os.getenv("MONGODB_URI")
            if not uri:
                raise ValueError("no MongoDB URI")

            vector_service._mongo_client = MongoClient(
                uri,
                maxPoolSize=5,
                serverSelectionTimeoutMS=4000,
                connectTimeoutMS=4000,
            )

        client = vector_service._mongo_client
        client.admin.command("ping")

        _mongo_ready = True
        return client["fitscore"]["users"]

    except Exception as error:
        print(f"⚠️ User store: MongoDB not used ({error}). Using memory.")
        _mongo_ready = False
        return None


def _hash_password(password: str, salt: str):
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120_000,
    )
    return digest.hex()


def make_token(email: str) -> str:
    email_b64 = base64.urlsafe_b64encode(email.lower().encode()).decode().rstrip("=")
    body = f"{email_b64}.{int(time.time())}"
    signature = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}.{signature}"


def public_user(email: str, name: str):
    return {
        "email": email,
        "name": name,
        "plan": "free",
        "analyses_left": 10,
    }


def register(email: str, password: str, name: str = ""):
    email = (email or "").strip().lower()
    name = (name or "").strip() or email.split("@")[0]

    if not email or "@" not in email:
        return None, "Enter a valid email address"
    if len(password or "") < 6:
        return None, "Password must be at least 6 characters"

    salt = secrets.token_hex(16)
    record = {
        "email": email,
        "name": name,
        "salt": salt,
        "password_hash": _hash_password(password, salt),
        "created": time.time(),
    }

    users = _collection()

    try:
        if users is not None:
            if users.find_one({"email": email}):
                return None, "This email is already registered"

            users.insert_one(record)
        else:
            if email in _memory_users:
                return None, "This email is already registered"

            _memory_users[email] = record

    except Exception as error:
        print(f"❌ Register error: {error}")
        return None, "Could not create the account. Try again."

    return public_user(email, name), ""


def login(email: str, password: str):
    email = (email or "").strip().lower()

    record = None

    try:
        users = _collection()

        if users is not None:
            record = users.find_one({"email": email})
        else:
            record = _memory_users.get(email)

    except Exception as error:
        print(f"❌ Login error: {error}")

    if not record:
        return None, "No account found for this email"

    hashed = _hash_password(password or "", record.get("salt", ""))

    if not hmac.compare_digest(hashed, record.get("password_hash", "")):
        return None, "Wrong password"

    return public_user(record["email"], record.get("name", "")), ""
