

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Request
from pydantic import BaseModel
from motor.motor_asyncio import AsyncIOMotorClient
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime
from typing import Optional, List
import uuid
import os
import hashlib
import secrets

app = FastAPI()

# CORS Setup
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# MongoDB Setup
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
client = AsyncIOMotorClient(MONGO_URI)
db = client["chat_app"]


# Password Hashing
def hash_password(password: str) -> str:
    salt = secrets.token_hex(8)
    return f"{salt}${hashlib.sha256((salt + password).encode()).hexdigest()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        salt, stored_hash = hashed_password.split('$')
        computed_hash = hashlib.sha256((salt + plain_password).encode()).hexdigest()
        return computed_hash == stored_hash
    except:
        return False


# Pydantic Models
class UserRegister(BaseModel):
    username: str
    password: str
    role: Optional[str] = "user"


class UserLogin(BaseModel):
    username: str
    password: str


class MessageCreate(BaseModel):
    sender_id: str
    content: str
    is_guest: bool = False


# WebSocket Manager
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        for connection in self.active_connections:
            await connection.send_json(message)


manager = ConnectionManager()


# API Endpoints
@app.post("/register")
async def register(user_data: UserRegister):
    if await db.users.find_one({"username": user_data.username}):
        raise HTTPException(status_code=400, detail="Username already exists")

    user_id = str(uuid.uuid4())
    await db.users.insert_one({
        "_id": user_id,
        "username": user_data.username,
        "role": user_data.role,
        "hashed_password": hash_password(user_data.password)
    })

    return {
        "status": "success",
        "user_id": user_id,
        "username": user_data.username
    }


@app.post("/login")
async def login(login_data: UserLogin):
    user = await db.users.find_one({"username": login_data.username})
    if not user or not verify_password(login_data.password, user["hashed_password"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    return {
        "status": "success",
        "user_id": user["_id"],
        "username": user["username"]
    }


@app.post("/guest")
async def create_guest(request: Request):
    guest_id = str(uuid.uuid4())
    client_ip = request.client.host if request.client.host else "unknown_ip"
    guest_username = f"guest_{client_ip.replace('.', '_')}"

    await db.users.insert_one({
        "_id": guest_id,
        "username": guest_username,
        "role": "guest"
    })
    return {
        "guest_id": guest_id,
        "username": guest_username
    }


@app.post("/messages")
async def send_message(message: MessageCreate):
    user = await db.users.find_one({"_id": message.sender_id})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not message.is_guest and "hashed_password" not in user:
        raise HTTPException(status_code=403, detail="Invalid user type")

    msg = {
        "_id": str(uuid.uuid4()),
        "sender_id": message.sender_id,
        "sender_name": user["username"],
        "content": message.content,
        "is_guest": message.is_guest,
        "timestamp": datetime.utcnow().isoformat()
    }

    await db.messages.insert_one(msg)
    return {"status": "Message sent"}


@app.get("/messages")
async def get_messages(limit: int = 100):
    messages = await db.messages.find().sort("timestamp", -1).limit(limit).to_list(limit)
    return messages




# WebSocket Endpoint with IP-based guest names
# @app.websocket("/ws/chat")
# async def websocket_endpoint(websocket: WebSocket):
#     await manager.connect(websocket)
#     try:
#         while True:
#             data = await websocket.receive_json()
#
#             # Get client IP address
#             client_ip = websocket.client.host if websocket.client.host else "unknown_ip"
#
#             user = await db.users.find_one({"_id": data["sender_id"]})
#             if not user:
#                 await websocket.send_json({"error": "Invalid user ID"})
#                 continue
#
#             # Set sender name based on user type
#             if data.get("is_guest", False):
#                 sender_name = f"guest_{client_ip.replace('.', '_')}"
#                 # Update guest username in DB if not already set
#                 if not user["username"].startswith("guest_"):
#                     await db.users.update_one(
#                         {"_id": data["sender_id"]},
#                         {"$set": {"username": sender_name}}
#                     )
#             else:
#                 sender_name = user["username"]
#
#             message = {
#                 "_id": str(uuid.uuid4()),
#                 "sender_id": data["sender_id"],
#                 "sender_name": sender_name,
#                 "content": data["content"],
#                 "is_guest": data.get("is_guest", False),
#                 "timestamp": datetime.utcnow().isoformat()
#             }
#
#             await db.messages.insert_one(message)
#             await manager.broadcast(message)
#
#     except WebSocketDisconnect:
#         manager.disconnect(websocket)
#     except Exception as e:
#         print(f"Error: {str(e)}")
#         manager.disconnect(websocket)





















@app.websocket("/ws/chat")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_json()

            client_ip = websocket.client.host if websocket.client.host else "unknown_ip"
            user = await db.users.find_one({"_id": data["sender_id"]})
            if not user:
                await websocket.send_json({"error": "Invalid user ID"})
                continue

            # Sender name (guest or registered user)
            if data.get("is_guest", False):
                sender_name = f"guest_{client_ip.replace('.', '_')}"
                if not user["username"].startswith("guest_"):
                    await db.users.update_one(
                        {"_id": data["sender_id"]},
                        {"$set": {"username": sender_name}}
                    )
            else:
                sender_name = user["username"]

            # Build message object
            message = {
                "_id": str(uuid.uuid4()),
                "sender_id": data["sender_id"],
                "sender_name": sender_name,
                "type": data.get("type", "text"),  # "text", "image", "mixed"
                "content": data.get("content", None),
                "image_base64": data.get("image_base64", None),
                "is_guest": data.get("is_guest", False),
                "timestamp": datetime.utcnow().isoformat()
            }

            await db.messages.insert_one(message)
            await manager.broadcast(message)

    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        print(f"Error: {str(e)}")
        manager.disconnect(websocket)



@app.get("/messages/all")
async def get_all_messages():
    messages = await db.messages.find().sort("timestamp", 1).to_list(None)
    return messages








@app.on_event("startup")
async def startup():
    if not await db.users.find_one({"username": "admin"}):
        await db.users.insert_one({
            "_id": str(uuid.uuid4()),
            "username": "admin",
            "role": "admin",
            "hashed_password": hash_password("admin123")
        })
        print("Default admin user created")


@app.get("/")
async def root():
    return {"message": "Chat App is running"}