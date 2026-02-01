from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime

class Token(BaseModel):
    access_token: str
    token_type: str

class TokenData(BaseModel):
    username: Optional[str] = None

class UserCreate(BaseModel):
    username: str
    password: str
    role: str = "worker"

class ProductCreate(BaseModel):
    sku: str
    name: str
    category_id: int
    unit: str
    description: Optional[str] = None

class ProductUpdate(BaseModel): 
    name: Optional[str] = None
    description: Optional[str] = None
    price: Optional[float] = None

class CategoryCreate(BaseModel):
    name: str

class SupplierCreate(BaseModel):
    name: str
    contact: Optional[str] = None

class ReceiptCreate(BaseModel):
    product_id: int
    supplier_id: int
    quantity: float
    price: float

class OrderItemCreate(BaseModel):
    product_id: int
    quantity: float

class OrderCreate(BaseModel):
    items: List[OrderItemCreate] 

class OrderResponse(BaseModel):
    id: int
    status: str
    created_at: datetime
    class Config:
        from_attributes = True