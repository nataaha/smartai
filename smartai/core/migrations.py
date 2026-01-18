

from smartai.connection.mongodb_manager import MongoDBManager


async def migrate_users(mongo: MongoDBManager):
    cursor = mongo.database["users"].find({"schema_version": 1})

    async for doc in cursor:
        # Add new fields for v2 schema
        await mongo.database["users"].update_one(
            {"_id": doc["_id"]},
            {"$set": {"phone": None, "schema_version": 2}},
        )
