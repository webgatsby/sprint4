import json
import logging
import os
import time
from typing import Dict, List, Optional

import motor.motor_asyncio
from bson import ObjectId
from fastapi import Body, FastAPI, HTTPException, status
from fastapi_cache import FastAPICache
from fastapi_cache.backends.redis import RedisBackend
from fastapi_cache.decorator import cache
from logmiddleware import RouterLoggingMiddleware, logging_config
from pydantic import BaseModel, Field
from pydantic.functional_validators import BeforeValidator
from pymongo import errors
from redis import asyncio as aioredis
from typing_extensions import Annotated

# Configure JSON logging
logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)

app = FastAPI()
app.add_middleware(
    RouterLoggingMiddleware,
    logger=logger,
)

DATABASE_URL = os.environ["MONGODB_URL"]
DATABASE_NAME = os.environ["MONGODB_DATABASE_NAME"]
REDIS_URL = os.getenv("REDIS_URL", None)


def nocache(*args, **kwargs):
    def decorator(func):
        return func
    return decorator


if REDIS_URL:
    cache = cache
else:
    cache = nocache


client = motor.motor_asyncio.AsyncIOMotorClient(DATABASE_URL)
db = client[DATABASE_NAME]

# Represents an ObjectId field in the database.
# It will be represented as a `str` on the model so that it can be serialized to JSON.
PyObjectId = Annotated[str, BeforeValidator(str)]


@app.on_event("startup")
async def startup():
    if REDIS_URL:
        redis = aioredis.from_url(REDIS_URL, encoding="utf8", decode_responses=True)
        FastAPICache.init(RedisBackend(redis), prefix="api:cache")


class UserModel(BaseModel):
    """
    Container for a single user record.
    """
    id: Optional[PyObjectId] = Field(alias="_id", default=None)
    age: int = Field(...)
    name: str = Field(...)


class UserCollection(BaseModel):
    """
    A container holding a list of `UserModel` instances.
    """
    users: List[UserModel]


async def get_per_shard_counts(collection_name: str) -> Dict[str, int]:
    """
    Возвращает количество документов по шардам для указанной коллекции.
    Работает через $collStats; если кластер не шардирован, вернёт {'single': <count>}.
    """
    coll = db.get_collection(collection_name)
    pipeline = [
        {"$collStats": {"storageStats": {}}},
        {"$project": {"_id": 0, "shard": "$shard", "count": "$storageStats.count"}},
    ]
    result: Dict[str, int] = {}
    async for doc in coll.aggregate(pipeline):
        shard_id = doc.get("shard", "single")
        result[shard_id] = int(doc.get("count", 0))
    # Если драйвер/кластер вернул пусто (маловероятно), fallback на обычный count
    if not result:
        result["single"] = int(await coll.estimated_document_count())
    return result


@app.get("/")
async def root():
    collection_names = await db.list_collection_names()

    # Базовая инфа о топологии
    topology_description = client.topology_description
    read_preference = client.client_options.read_preference
    topology_type = topology_description.topology_type_name
    replicaset_name = topology_description.replica_set_name

    # Список шардов (если есть)
    shards_meta = None
    if topology_type == "Sharded":
        shards_list = await client.admin.command("listShards")
        shards_meta = {sh["_id"]: {"host": sh["host"]} for sh in shards_list.get("shards", [])}

    # Статистика по коллекциям: общий count и разбивка по шардам
    collections = {}
    for cname in collection_names:
        per_shard = await get_per_shard_counts(cname)
        total_count = sum(per_shard.values())
        collections[cname] = {
            "documents_count": total_count,
            "per_shard_documents_count": per_shard,
        }

    # Дополнительная справочная информация (реплика может отсутствовать в sharded-сценарии)
    try:
        replica_status = await client.admin.command("replSetGetStatus")
        replica_status = json.dumps(replica_status, indent=2, default=str)
    except errors.OperationFailure:
        replica_status = "No Replicas"

    # Собираем удобный блок по шардам: для каждого шарда — counts по коллекциям
    shards = None
    if shards_meta:
        shards = {}
        # подготовим список уникальных shard_id из всех коллекций
        shard_ids = set()
        for cstats in collections.values():
            shard_ids.update(cstats["per_shard_documents_count"].keys())
        # если встречается 'single', это не шардированный кластер для конкретной коллекции
        shard_ids.discard("single")

        for shard_id, meta in shards_meta.items():
            if shard_ids and shard_id not in shard_ids:
                # шард существует, но коллекции могли ещё не быть распределены сюда — покажем нули
                per_coll_counts = {c: 0 for c in collection_names}
            else:
                per_coll_counts = {
                    c: collections[c]["per_shard_documents_count"].get(shard_id, 0)
                    for c in collection_names
                }
            shards[shard_id] = {
                "host": meta["host"],
                "collections": per_coll_counts,
            }

    cache_enabled = False
    if REDIS_URL:
        cache_enabled = FastAPICache.get_enable()

    return {
        "mongo_topology_type": topology_type,
        "mongo_replicaset_name": replicaset_name,
        "mongo_db": DATABASE_NAME,
        "read_preference": str(read_preference),
        "mongo_nodes": client.nodes,
        "mongo_primary_host": client.primary,
        "mongo_secondary_hosts": client.secondaries,
        "mongo_is_primary": client.is_primary,
        "mongo_is_mongos": client.is_mongos,
        "collections": collections,
        "shards": shards,             # <— здесь по каждому шару — counts по коллекциям
        "cache_enabled": cache_enabled,
        "status": "OK",
    }


@app.get("/{collection_name}/count")
async def collection_count(collection_name: str):
    collection = db.get_collection(collection_name)
    items_count = await collection.count_documents({})
    return {"status": "OK", "mongo_db": DATABASE_NAME, "items_count": items_count}


@app.get(
    "/{collection_name}/users",
    response_description="List all users",
    response_model=UserCollection,
    response_model_by_alias=False,
)
@cache(expire=60 * 1)
async def list_users(collection_name: str):
    """
    List all of the user data in the database.
    The response is unpaginated and limited to 1000 results.
    """
    time.sleep(1)
    collection = db.get_collection(collection_name)
    return UserCollection(users=await collection.find().to_list(1000))


@app.get(
    "/{collection_name}/users/{name}",
    response_description="Get a single user",
    response_model=UserModel,
    response_model_by_alias=False,
)
async def show_user(collection_name: str, name: str):
    """
    Get the record for a specific user, looked up by `name`.
    """
    collection = db.get_collection(collection_name)
    if (user := await collection.find_one({"name": name})) is not None:
        return user
    raise HTTPException(status_code=404, detail=f"User {name} not found")


@app.post(
    "/{collection_name}/users",
    response_description="Add new user",
    response_model=UserModel,
    status_code=status.HTTP_201_CREATED,
    response_model_by_alias=False,
)
async def create_user(collection_name: str, user: UserModel = Body(...)):
    """
    Insert a new user record.

    A unique `id` will be created and provided in the response.
    """
    collection = db.get_collection(collection_name)
    new_user = await collection.insert_one(
        user.model_dump(by_alias=True, exclude=["id"])
    )
    created_user = await collection.find_one({"_id": new_user.inserted_id})
    return created_user
