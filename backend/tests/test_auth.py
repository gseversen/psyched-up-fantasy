from backend.services.auth_service import hash_password, verify_password


def test_verify_password_accepts_correct_password():
    hashed = hash_password("password123")
    assert hashed != "password123"
    assert verify_password("password123", hashed)


def test_verify_password_rejects_wrong_password():
    assert not verify_password("password124", hash_password("password123"))


def test_verify_password_rejects_unusable_hash():
    assert not verify_password("password123", "!")


def test_verify_password_rejects_overlong_password():
    assert not verify_password("x" * 73, hash_password("password123"))
