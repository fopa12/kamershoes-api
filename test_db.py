import asyncio
from sqlalchemy import text
from app.core.db import engine

async def main():
    async with engine.connect() as conn:
        result = await conn.execute(text("select 1"))
        print("Connexion OK :", result.scalar())

asyncio.run(main())