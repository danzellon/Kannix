"""LOCAL DEVELOPMENT ONLY: create a demo company, branch, warehouse and OWNER login.

Usage (PowerShell, with KAANIX_CLOUD_DATABASE_URL pointing at a disposable SQLite DB):
    python dev_create_owner.py <username> <email> <password>
Never run this against a real/production database.
"""
import os
import sys
import uuid

from argon2 import PasswordHasher
from sqlalchemy import select

from app.database import create_database_engine, session_factory
from app.models import Branch, CloudUser, Company, Warehouse


def main():
    if len(sys.argv) != 4:
        sys.exit("Usage: python dev_create_owner.py <username> <email> <password>")
    username, email, password = sys.argv[1].strip().lower(), sys.argv[2].strip().lower(), sys.argv[3]
    url = os.environ.get("KAANIX_CLOUD_DATABASE_URL", "")
    if os.environ.get("KAANIX_ENV") != "development" or not url.startswith("sqlite"):
        sys.exit("Refusing: only runs with KAANIX_ENV=development and a SQLite database URL.")
    if len(password) < 8:
        sys.exit("Password must be at least 8 characters.")

    session = session_factory(create_database_engine())()
    if session.scalar(select(CloudUser).where((CloudUser.username == username) | (CloudUser.email == email))):
        sys.exit(f"A user with username '{username}' or email '{email}' already exists.")

    company = session.scalar(select(Company).limit(1))
    if not company:
        company = Company(global_id=str(uuid.uuid4()), name="KAANIX Dev Company", subscription_status="ACTIVE")
        session.add(company)
        session.flush()
    branch = session.scalar(select(Branch).where(Branch.company_id == company.id).limit(1))
    if not branch:
        branch = Branch(company_id=company.id, global_id=str(uuid.uuid4()), name="Main Branch", code="MAIN")
        session.add(branch)
        session.flush()
    if not session.scalar(select(Warehouse).where(Warehouse.branch_id == branch.id).limit(1)):
        session.add(Warehouse(company_id=company.id, branch_id=branch.id, name="Main Warehouse",
                              code="MAIN", is_default=True))

    session.add(CloudUser(company_id=company.id, email=email, username=username, display_name=username.title(),
                          password_hash=PasswordHasher().hash(password), role="OWNER", all_branches=True))
    session.commit()
    print(f"Created OWNER '{username}' ({email}) in company '{company.name}'.")


if __name__ == "__main__":
    main()
