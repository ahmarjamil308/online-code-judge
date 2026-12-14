import datetime
from sqlalchemy import (
    Column, Integer, String, Text, Boolean, Float, DateTime, ForeignKey, JSON, Table
)
from sqlalchemy.orm import relationship
from .database import Base

test_problems = Table(
    "test_problems",
    Base.metadata,
    Column("test_id", Integer, ForeignKey("tests.id", ondelete="CASCADE"), primary_key=True),
    Column("problem_id", Integer, ForeignKey("problems.id", ondelete="CASCADE"), primary_key=True),
)

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    full_name = Column(String(255), nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(50), nullable=False, default="student")  # admin, teacher, student
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    verification_token = Column(String(255), nullable=True)
    reset_token = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

class Problem(Base):
    __tablename__ = "problems"

    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String(255), unique=True, index=True, nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    time_limit_sec = Column(Float, default=2.0)
    memory_limit_mb = Column(Integer, default=128)
    output_limit_kb = Column(Integer, default=64)
    scoring_mode = Column(String(50), default="partial")  # partial | all_or_nothing
    comparison_mode = Column(String(50), default="trimmed")  # exact | trimmed | whitespace_insensitive
    test_weight = Column(Float, default=0.8)
    ai_weight = Column(Float, default=0.2)
    starter_code = Column(JSON, default=dict)  # {"python": "...", "cpp": "...", "java": "..."}
    reference_solution = Column(Text, nullable=False)
    reference_language = Column(String(50), default="python")
    reference_verified = Column(Boolean, default=False)
    is_published = Column(Boolean, default=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    test_cases = relationship("TestCase", back_populates="problem", cascade="all, delete-orphan")

class TestCase(Base):
    __tablename__ = "test_cases"

    id = Column(Integer, primary_key=True, index=True)
    problem_id = Column(Integer, ForeignKey("problems.id", ondelete="CASCADE"), nullable=False)
    order_index = Column(Integer, nullable=False)
    input_data = Column(Text, nullable=False)
    expected_output = Column(Text, nullable=False)
    is_public = Column(Boolean, default=False)
    points = Column(Float, default=10.0)

    problem = relationship("Problem", back_populates="test_cases")

class Test(Base):
    __tablename__ = "tests"

    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String(255), unique=True, index=True, nullable=False)
    title = Column(String(255), nullable=False)
    access_code = Column(String(50), unique=True, index=True, nullable=False)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    duration_minutes = Column(Integer, default=90)
    results_released = Column(Boolean, default=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    problems = relationship("Problem", secondary=test_problems)

class Submission(Base):
    __tablename__ = "submissions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    problem_id = Column(Integer, ForeignKey("problems.id", ondelete="CASCADE"), nullable=False)
    test_id = Column(Integer, ForeignKey("tests.id", ondelete="SET NULL"), nullable=True)
    language = Column(String(50), nullable=False)
    source_code = Column(Text, nullable=False)
    status = Column(String(50), default="Queued")  # Queued, Running, Completed
    verdict = Column(String(50), default="Pending")  # Accepted, Wrong Answer, Compilation Error, Runtime Error, Time Limit Exceeded, Memory Limit Exceeded, Output Limit Exceeded, Internal Error
    passed_cases = Column(Integer, default=0)
    total_cases = Column(Integer, default=0)
    test_score = Column(Float, default=0.0)
    ai_score = Column(Float, nullable=True)
    ai_feedback = Column(JSON, nullable=True)
    final_score = Column(Float, default=0.0)
    override_score = Column(Float, nullable=True)
    error_detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    user = relationship("User")
    problem = relationship("Problem")
