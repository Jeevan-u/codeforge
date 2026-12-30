"""Seed DSA problems and sample/hidden test cases idempotently."""

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Problem, TestCase

SEED_PROBLEMS = [
    {
        "slug": "a-plus-b",
        "title": "A + B",
        "difficulty": "Easy",
        "description": (
            "Read two integers `a` and `b` separated by whitespace from standard input. "
            "Print their sum `a + b` to standard output."
        ),
        "time_limit_ms": 2000,
        "memory_limit_mb": 128,
        "cases": [
            ("2 3\n", "5", True),
            ("0 0\n", "0", True),
            ("-10 25\n", "15", False),
            ("1000000000 -999999999\n", "1", False),
            ("-7 -8\n", "-15", False),
        ],
    },
    {
        "slug": "valid-palindrome",
        "title": "Valid Palindrome",
        "difficulty": "Easy",
        "description": (
            "Given a string on standard input, print `YES` if it reads the same forwards and backwards "
            "(after stripping leading/trailing whitespace) and `NO` otherwise. Case-sensitive."
        ),
        "time_limit_ms": 2000,
        "memory_limit_mb": 128,
        "cases": [
            ("racecar\n", "YES", True),
            ("hello\n", "NO", True),
            ("a\n", "YES", False),
            ("abba\n", "YES", False),
            ("Abba\n", "NO", False),
        ],
    },
    {
        "slug": "max-subarray",
        "title": "Maximum Subarray Sum (Kadane)",
        "difficulty": "Medium",
        "description": (
            "Line 1 contains integer `n` (1 <= n <= 200000). Line 2 contains `n` space-separated integers "
            "(possibly negative). Print the maximum sum of any non-empty contiguous subarray."
        ),
        "time_limit_ms": 2000,
        "memory_limit_mb": 128,
        "cases": [
            ("9\n-2 1 -3 4 -1 2 1 -5 4\n", "6", True),
            ("3\n-5 -2 -9\n", "-2", True),
            ("1\n42\n", "42", False),
            ("5\n1 2 3 4 5\n", "15", False),
            ("200000\n" + " ".join(["1"] * 200000) + "\n", "200000", False),
        ],
    },
    {
        "slug": "fibonacci",
        "title": "Nth Fibonacci Number",
        "difficulty": "Easy",
        "description": (
            "Given an integer `n` (0 <= n <= 90), print F(n) where F(0)=0, F(1)=1, and F(n)=F(n-1)+F(n-2)."
        ),
        "time_limit_ms": 2000,
        "memory_limit_mb": 128,
        "cases": [
            ("0\n", "0", True),
            ("1\n", "1", True),
            ("10\n", "55", False),
            ("50\n", "12586269025", False),
            ("90\n", "2880067194370816120", False),
        ],
    },
]


def seed_problems() -> None:
    with SessionLocal() as session:
        for spec in SEED_PROBLEMS:
            existing = session.scalar(select(Problem).where(Problem.slug == spec["slug"]))
            if existing is not None:
                continue
            problem = Problem(
                slug=spec["slug"],
                title=spec["title"],
                description=spec["description"],
                difficulty=spec["difficulty"],
                time_limit_ms=spec["time_limit_ms"],
                memory_limit_mb=spec["memory_limit_mb"],
            )
            session.add(problem)
            session.flush()
            for idx, (inp, expected, is_sample) in enumerate(spec["cases"]):
                session.add(
                    TestCase(
                        problem_id=problem.id,
                        ordinal=idx,
                        input=inp,
                        expected_output=expected,
                        is_sample=is_sample,
                    )
                )
        session.commit()
