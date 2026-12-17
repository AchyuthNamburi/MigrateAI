from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


class Item(BaseModel):
    name: str
    quantity: int


@app.post("/items", response_model=Item, status_code=201)
def create_item(item: Item):
    return Item(name=item.name.strip(), quantity=item.quantity).dict()
