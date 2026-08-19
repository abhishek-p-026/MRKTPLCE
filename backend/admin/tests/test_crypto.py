import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.crypto import cipher, FernetCipher


def test_encrypt_decrypt_roundtrip():
    plain = "intuit-secret-12345"
    enc = cipher.encrypt(plain)
    assert enc != plain
    assert cipher.decrypt(enc) == plain


def test_encrypt_none_passthrough():
    assert cipher.encrypt(None) is None
    assert cipher.decrypt(None) is None


def test_is_encrypted_detects_plaintext():
    assert cipher.is_encrypted("not-a-fernet-token") is False
    enc = cipher.encrypt("hello")
    assert cipher.is_encrypted(enc) is True


def test_independent_cipher_with_explicit_key():
    from cryptography.fernet import Fernet
    key = Fernet.generate_key()
    c = FernetCipher(key)
    assert c.decrypt(c.encrypt("abc")) == "abc"