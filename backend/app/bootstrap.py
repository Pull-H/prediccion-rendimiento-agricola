import argparse
import getpass
import os
from sqlalchemy import select
from .db import Base, SessionLocal, engine
from .models import User
from .security import hasher


def create_admin(email: str, name: str, password: str, if_missing: bool = False) -> str:
    if len(password) < 12:
        raise SystemExit("La contraseña debe tener al menos 12 caracteres")
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == email)):
            if if_missing:
                return "El administrador ya existe; no se modificó"
            raise SystemExit("El usuario ya existe")
        db.add(User(email=email, name=name, role="admin", password_hash=hasher.hash(password)))
        db.commit()
    return "Administrador creado"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--email")
    parser.add_argument("--name", default="Administrador")
    parser.add_argument("--from-env", action="store_true",
                        help="Leer ADMIN_EMAIL, ADMIN_PASSWORD y ADMIN_NAME del entorno (despliegues no interactivos)")
    parser.add_argument("--if-missing", action="store_true", help="No fallar si el correo ya existe")
    args = parser.parse_args()
    if args.from_env:
        email, password = os.getenv("ADMIN_EMAIL", "").strip(), os.getenv("ADMIN_PASSWORD", "")
        if not email or not password:
            print("ADMIN_EMAIL o ADMIN_PASSWORD sin definir; no se crea administrador")
            return
        print(create_admin(email, os.getenv("ADMIN_NAME", args.name), password, args.if_missing))
        return
    if not args.email:
        parser.error("--email es obligatorio sin --from-env")
    password = getpass.getpass("Nueva contraseña de administrador: ").rstrip("\r\n")
    print(create_admin(args.email, args.name, password, args.if_missing))


if __name__ == "__main__":
    main()
