import getpass

from argon2 import PasswordHasher
from cryptography.fernet import Fernet


def main() -> None:
    password = getpass.getpass("New operator password (at least 15 characters): ")
    if not 15 <= len(password) <= 1024:
        raise SystemExit("Password must contain 15 to 1024 characters")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords do not match")
    print(f"ADMIN_PASSWORD_HASH='{PasswordHasher().hash(password)}'")
    print(f"ENCRYPTION_KEYS={Fernet.generate_key().decode()}")


if __name__ == "__main__":
    main()
