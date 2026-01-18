import asyncio
from typing import Any

from smartai.connection.mongodb_manager import MongoDBManager



#mongo: MongoDBManager | None = None  # Set in FastAPI lifespan

# -----------------------------
# Outbox worker
# -----------------------------
async def outbox_worker(mongo: MongoDBManager):
    if not mongo:
        raise RuntimeError("Mongo not initialized")

    async for change in mongo.watch_collection("outbox"):
        doc = change.get("fullDocument")
        if not doc or doc.get("processed"):
            continue

        # TODO: Publish to Kafka / Redis / webhook
        print("Publishing event:", doc)

        # Mark processed
        await mongo.database["outbox"].update_one(
            {"_id": doc["_id"]},
            {"$set": {"processed": True}},
        )

# -----------------------------
# Example change stream watcher
# -----------------------------
async def watch_uploads_collection(mongo: MongoDBManager):
    if not mongo:
        raise RuntimeError("Mongo not initialized")

    async for change in mongo.watch_collection("uploads"):
        print("Upload collection changed:", change)

# -----------------------------
# Task runner
# -----------------------------
async def start_workers(mongo: MongoDBManager):
    await asyncio.gather(
        outbox_worker(mongo=mongo),
        watch_uploads_collection(mongo=mongo),
    )
