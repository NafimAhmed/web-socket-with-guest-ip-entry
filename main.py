





from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from motor.motor_asyncio import AsyncIOMotorClient
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime
from typing import List
import uuid
import os

# Create FastAPI app
app = FastAPI()

# CORS (allow all for dev)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# MongoDB client
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
client = AsyncIOMotorClient(MONGO_URI)
db = client["chat_app"]

# Pydantic models
class User(BaseModel):
    username: str
    role: str  # "admin" or "user"

class Message(BaseModel):
    sender_id: str
    content: str

# REST API routes
@app.post("/users")
async def create_user(user: User):
    if user.role not in ["admin", "user"]:
        raise HTTPException(status_code=400, detail="Role must be 'admin' or 'user'")
    user_data = {
        "_id": str(uuid.uuid4()),
        "username": user.username,
        "role": user.role
    }
    await db.users.insert_one(user_data)
    return user_data

@app.get("/users")
async def list_users():
    return await db.users.find().to_list(100)

@app.post("/messages")
async def send_message(msg: Message):
    sender = await db.users.find_one({"_id": msg.sender_id})
    if not sender or sender["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only admins can send messages")
    message = {
        "_id": str(uuid.uuid4()),
        "sender_id": msg.sender_id,
        "content": msg.content,
        "timestamp": datetime.utcnow().isoformat()
    }
    await db.messages.insert_one(message)
    return {"status": "Message sent"}

@app.get("/messages")
async def get_messages():
    messages = await db.messages.find().sort("timestamp", -1).to_list(100)
    return messages

# WebSocket manager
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

# WebSocket endpoint
@app.websocket("/ws/chat")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_json()
            sender = await db.users.find_one({"_id": data["sender_id"]})
            if not sender or sender["role"] != "admin":
                await websocket.send_json({"error": "Only admins can send messages"})
                continue
            message = {
                "_id": str(uuid.uuid4()),
                "sender_id": data["sender_id"],
                "content": data["content"],
                "timestamp": datetime.utcnow().isoformat()
            }
            await db.messages.insert_one(message)
            await manager.broadcast(message)
    except WebSocketDisconnect:
        manager.disconnect(websocket)

@app.get("/")
def root():
    return {"message": "Chat App is running"}

