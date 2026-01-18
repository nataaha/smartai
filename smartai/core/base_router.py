from fastapi import APIRouter, HTTPException, Depends, Query
from smartai.auth.userModel import User
from smartai.auth.utils import get_current_user
from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.core.dependencies import get_mongo_client
from smartai.core.utils.helpers import is_pydantic_object_id
from sqlmodel import select
from typing import Annotated, List, TypeVar, Generic, Type
import uuid

T = TypeVar('T')
TCreate = TypeVar('TCreate')
TUpdate = TypeVar('TUpdate')

dbManager = Annotated[PostgreSQLManager, Depends(get_mongo_client)]

class CRUDRouter(Generic[T, TCreate, TUpdate]):
    def __init__(self, model: Type[T], create_model: Type[TCreate], update_model: Type[TUpdate], prefix: str = ""):
        """
        Initialize the CRUDRouter.

        Args:
            model: The SQLModel of the objects being manipulated.
            create_model: The Pydantic model used to validate creation data.
            update_model: The Pydantic model used to validate update data.
            prefix: The prefix to use for the API endpoints.
        """
        self.router = APIRouter(prefix=prefix, tags=[prefix.strip("/")])
        self.model = model
        self.create_model = create_model
        self.update_model = update_model
        self._setup_routes()
    
    def _setup_routes(self):
        """
        Sets up the CRUD API endpoints for the given model.

        Includes endpoints for creating one or many objects, retrieving all objects,
        retrieving a single object by ID, updating one or many objects by ID,
        and deleting one or many objects by ID.
        """
        @self.router.post("", response_model=self.model)
        @self.router.post("/", response_model=self.model)
        async def create_one(self, item: self.create_model, session: dbManager) -> self.model:
            """Create a single object of type `self.model`.

            Args:
                item: The object to be created, of type `self.create_model`.
                session: The database session, of type `dbManager`.

            Returns:
                The created object, of type `self.model`.
            """
            db_item = self.model(**item.dict(exclude_unset=True))
            await session.add(db_item)
            return db_item
        
        @self.router.post("/bulk", response_model=List[self.model])
        async def create_many(items: List[self.create_model], session: dbManager):
            db_items = [self.model(**item.dict()) for item in items]
            session.add_all(db_items)
            session.commit()
            for item in db_items:
                session.refresh(item)
            return db_items
        
        @self.router.get("", response_model=List[self.model])
        @self.router.get("/", response_model=List[self.model])
        async def get_all(
            session: dbManager,
            skip: int = Query(0, ge=0),
            limit: int = Query(100, ge=1, le=1000),
 
        ):
            statement = select(self.model).offset(skip).limit(limit)
            results = await session.exec(statement)
            return results.all()
        
        @self.router.get("/{item_id}", response_model=self.model)
        def get_by_id(item_id: uuid.UUID, session: dbManager):
            item = session.get(self.model, item_id)
            if not item:
                raise HTTPException(status_code=404, detail=f"{self.model.__name__} not found")
            return item
        
        @self.router.put("/{id}", response_model=self.model)
        async def update_one(id: uuid.UUID | str , document: self.update_model, session: dbManager, sql:bool = False, user: User=Depends(get_current_user)):
            if sql:
                db_item = session.get(self.model, id)
                if not db_item:
                    raise HTTPException(status_code=404, detail=f"{self.model.__name__} not found")
                
                item_data = document.dict(exclude_unset=True)
                for key, value in item_data.items():
                    setattr(db_item, key, value)
                
                session.add(db_item)
                session.commit()
                session.refresh(db_item)
                return db_item
            else:
                print(f"{is_pydantic_object_id(id)}:{is_pydantic_object_id(document.id)}:ID:{id}::: doc::{document}")
                try:
                    if is_pydantic_object_id(id) and is_pydantic_object_id(document.id):
                        old_document = await self.model.get(document.id)
                        if old_document is None:
                            document.created_by = user.id
                        document.updated_by = user.id
                        data = self.model(**document.model_dump())
                        await data.save()
                        return data
                    else:
                        document = self.model.set({self.model.id: id})
                        old_document = await self.model.get(document.id)
                        if old_document is None:
                            document.created_by = user.id
                        document.updated_by = user.id
                        data = self.model(**document.model_dump())
                        await data.save()
                        return data
                except Exception as e:
                    print(f"Error: {e}")
                    return document


        @self.router.put("", response_model=List[self.model])
        @self.router.put("/", response_model=List[self.model])
        def update_many(updates: List[dict], session: dbManager):
            # Expects list of {id: uuid, ...fields}
            results = []
            for update_data in updates:
                item_id = update_data.pop('id')
                db_item = session.get(self.model, item_id)
                if db_item:
                    for key, value in update_data.items():
                        setattr(db_item, key, value)
                    session.add(db_item)
                    results.append(db_item)
            
            session.commit()
            for item in results:
                session.refresh(item)
            return results
        
        @self.router.delete("/{item_id}")
        def delete_one(item_id: uuid.UUID, session: dbManager):
            item = session.get(self.model, item_id)
            if not item:
                raise HTTPException(status_code=404, detail=f"{self.model.__name__} not found")
            session.delete(item)
            session.commit()
            return {"message": f"{self.model.__name__} deleted successfully"}

        @self.router.delete("")
        @self.router.delete("/")
        def delete_many(item_ids: List[uuid.UUID], session: dbManager):
            statement = select(self.model).where(self.model.id.in_(item_ids))
            items = session.exec(statement).all()
            
            for item in items:
                session.delete(item)
            
            session.commit()
            return {"message": f"{len(items)} {self.model.__name__}(s) deleted successfully"}