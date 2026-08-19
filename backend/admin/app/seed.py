from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.security import get_password_hash
from app.models.user import User, UserRole

async def seed_initial_data(db: AsyncSession):
    # Seed Super Admin User
    admin_check = await db.execute(select(User).where(User.email == "admin@mrktplc.com"))
    if not admin_check.scalar_one_or_none():
        admin = User(
            email="admin@mrktplc.com",
            full_name="Super Admin",
            hashed_password=get_password_hash("Admin@123456"),
            role=UserRole.ADMIN,
            is_active=True
        )
        db.add(admin)

    # Seed Developer User
    dev_check = await db.execute(select(User).where(User.email == "dev@mrktplc.com"))
    if not dev_check.scalar_one_or_none():
        dev = User(
            email="dev@mrktplc.com",
            full_name="Alex Developer",
            hashed_password=get_password_hash("Dev@123456"),
            role=UserRole.DEVELOPER,
            is_active=True
        )
        db.add(dev)

    await db.commit()
