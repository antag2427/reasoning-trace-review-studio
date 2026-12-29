from app.security import hash_password, make_session, read_session, verify_password


def test_password_hash_is_salted_and_verified():
    one = hash_password("A-long-secure-password-123!")
    two = hash_password("A-long-secure-password-123!")
    assert one != two
    assert verify_password("A-long-secure-password-123!", one)
    assert not verify_password("wrong", one)


def test_signed_session_round_trip_and_tamper_rejection():
    token = make_session("user-id", 3)
    assert read_session(token)["sub"] == "user-id"
    assert read_session(token)["sv"] == 3
    assert read_session(token + "tampered") is None
