"""Tests for appdb.passwords, argon2id password hashing."""

from __future__ import annotations

from argon2 import PasswordHasher

from appdb.passwords import hash_password, needs_rehash, verify_password


def test_a_password_verifies_against_its_own_hash() -> None:
    encoded = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", encoded) is True


def test_the_wrong_password_fails_verification() -> None:
    encoded = hash_password("correct horse battery staple")
    assert verify_password("wrong password", encoded) is False


def test_two_hashes_of_the_same_password_differ() -> None:
    first = hash_password("repeated-password")
    second = hash_password("repeated-password")
    assert first != second


def test_both_salted_hashes_still_verify() -> None:
    password = "repeated-password"
    assert verify_password(password, hash_password(password)) is True
    assert verify_password(password, hash_password(password)) is True


def test_verify_returns_false_for_a_garbage_hash() -> None:
    """A malformed hash fails closed: False, never an exception."""
    assert verify_password("any-password", "not-an-argon2-hash") is False


def test_verify_returns_false_for_an_empty_hash() -> None:
    assert verify_password("any-password", "") is False


def test_the_hash_is_argon2id() -> None:
    encoded = hash_password("a-password")
    assert encoded.startswith("$argon2id$")


def test_an_empty_password_can_be_hashed_and_verified() -> None:
    """Password length is the caller's concern; hashing accepts an empty one."""
    encoded = hash_password("")
    assert verify_password("", encoded) is True
    assert verify_password("x", encoded) is False


def test_a_current_hash_does_not_need_rehashing() -> None:
    assert needs_rehash(hash_password("a-password")) is False


def test_a_hash_with_weaker_parameters_needs_rehashing() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("pw")
    assert needs_rehash(weak) is True


def test_needs_rehash_returns_false_for_a_garbage_hash() -> None:
    """A malformed hash fails closed: False, never an exception."""
    assert needs_rehash("not-an-argon2-hash") is False
