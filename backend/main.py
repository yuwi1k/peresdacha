from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import func
from passlib.context import CryptContext
from datetime import datetime, timedelta
from typing import List
from jose import JWTError, jwt 

import models, schemas
from database import engine, Base, get_db

SECRET_KEY = "my_super_secret_key_change_this_in_prod"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Warehouse ERP System")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

# ===========================
# 🔐 AUTH & SECURITY CORE
# ===========================

def create_access_token(data: dict, expires_delta: timedelta | None = None):
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

async def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    user = db.query(models.User).filter(models.User.username == username).first()
    if user is None:
        raise credentials_exception
    return user

@app.post("/token", response_model=schemas.Token)
async def login_for_access_token(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.username == form_data.username).first()
    if not user or not pwd_context.verify(form_data.password, user.password_hash):
        raise HTTPException(status_code=400, detail="Incorrect username or password")
    
    access_token = create_access_token(
        data={"sub": user.username, "role": user.role},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    return {"access_token": access_token, "token_type": "bearer"}

@app.post("/auth/register")
def register(user: schemas.UserCreate, db: Session = Depends(get_db)):
    if db.query(models.User).filter(models.User.username == user.username).first():
        raise HTTPException(status_code=400, detail="Username taken")
    hashed = pwd_context.hash(user.password)
    new_user = models.User(username=user.username, password_hash=hashed, role=user.role)
    db.add(new_user)
    db.commit()
    return {"msg": "User created"}

# ===========================
# 📦 PRODUCTS (CRUD)
# ===========================

@app.post("/products", dependencies=[Depends(get_current_user)])
def create_product(prod: schemas.ProductCreate, db: Session = Depends(get_db)):
    new_prod = models.Product(**prod.model_dump())
    db.add(new_prod)
    db.commit()
    return new_prod

@app.get("/products")
def read_products(db: Session = Depends(get_db)):
    return db.query(models.Product).all()

@app.delete("/products/{id}", dependencies=[Depends(get_current_user)])
def delete_product(id: int, db: Session = Depends(get_db)):
    prod = db.query(models.Product).filter(models.Product.id == id).first()
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found")
    db.delete(prod)
    db.commit()
    return {"msg": "Deleted"}

@app.post("/categories")
def create_cat(cat: schemas.CategoryCreate, db: Session = Depends(get_db)):
    db.add(models.Category(name=cat.name))
    db.commit()
    return {"msg": "ok"}

@app.post("/suppliers")
def create_sup(sup: schemas.SupplierCreate, db: Session = Depends(get_db)):
    db.add(models.Supplier(name=sup.name))
    db.commit()
    return {"msg": "ok"}

# ===========================
# 🏭 WAREHOUSE & ORDERS
# ===========================

# Вспомогательная функция для списания (FIFO)
def process_fifo_writeoff(db: Session, product_id: int, qty_needed: float):
    total_stock = db.query(func.sum(models.StockBatch.quantity))\
        .filter(models.StockBatch.product_id == product_id).scalar() or 0
    
    if total_stock < qty_needed:
        raise ValueError(f"Not enough stock. Available: {total_stock}, Needed: {qty_needed}")

    batches = db.query(models.StockBatch).filter(
        models.StockBatch.product_id == product_id,
        models.StockBatch.quantity > 0
    ).order_by(models.StockBatch.created_at.asc()).all()

    remaining = qty_needed
    for batch in batches:
        if remaining <= 0: break
        if batch.quantity >= remaining:
            batch.quantity -= remaining
            remaining = 0
        else:
            remaining -= batch.quantity
            batch.quantity = 0

@app.post("/warehouse/receipt", dependencies=[Depends(get_current_user)])
def receipt(data: schemas.ReceiptCreate, db: Session = Depends(get_db)):
    db.add(models.StockBatch(
        product_id=data.product_id, 
        supplier_id=data.supplier_id, 
        quantity=data.quantity, 
        initial_quantity=data.quantity, 
        price=data.price
    ))
    db.commit()
    return {"msg": "Receipt successful"}

@app.get("/warehouse/inventory")
def get_inventory(db: Session = Depends(get_db)):
    results = db.query(
        models.Product.name,
        models.Product.sku,
        func.sum(models.StockBatch.quantity).label("total")
    ).join(models.StockBatch).group_by(models.Product.id).all()
    
    return [
        {
            "product": row[0], 
            "sku": row[1], 
            "quantity": row[2]
        } 
        for row in results
    ]

# --- ЗАКАЗЫ ---
@app.post("/orders", response_model=schemas.OrderResponse)
def create_order(order_data: schemas.OrderCreate, 
                 current_user: models.User = Depends(get_current_user), 
                 db: Session = Depends(get_db)):
    
    try:
        new_order = models.Order(user_id=current_user.id)
        db.add(new_order)
        db.flush() 

        for item in order_data.items:
            process_fifo_writeoff(db, item.product_id, item.quantity)
            
            db_item = models.OrderItem(
                order_id=new_order.id,
                product_id=item.product_id,
                quantity=item.quantity,
                price_at_moment=0 
            )
            db.add(db_item)
        
        db.commit()
        db.refresh(new_order)
        return new_order

    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))