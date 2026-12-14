# Online Code Judge Platform (Almost Working Version)

**Group Members:**
1. Ahmar Jamil - Sap 48972
2. M.Shoaib Mustafa- Sap 48068

## Project Description
A containerized Online Code Judge Platform supporting role-based access control (Admin, Teacher/Judge, Student), isolated Docker sandbox code execution across multiple languages, Redis-backed asynchronous submission processing, AI-assisted code evaluation and test case generation, and email notifications via Mailpit.

## Supported Languages
* **Python 3** (python:3.11-slim)
* **C++** (gcc:13-bookworm, C++17/O2)
* **Java** (eclipse-temurin:17-jdk-jammy)

## Quick Start (From Fresh Clone)

1. **Clone & Configure Environment:**
   git clone [https://github.com/ahmarjamil308/online-code-judge.git](https://github.com/ahmarjamil308/online-code-judge.git)
   cd online-code-judge
   cp .env.example .env

2. **Start All Services:**
   docker compose up -d --build
   - Web Application & API: http://localhost:8000
   - Health Endpoint: http://localhost:8000/health
   - Mailpit Email Catcher: http://localhost:8025

3. **Run Database Migrations:**
   docker compose exec web python -m app.migrate

4. **Seed Demo Data (Idempotent):**
   docker compose exec web python -m app.seed

5. **Run Automated Test Suite:**
   docker compose exec web pytest -v

## Seeded Demo Accounts (from .env.example)
* **Admin (Separate Admin Login Portal):** admin@example.com / AdminPass123!
* **Teacher / Judge 1:** judge1@example.com / JudgePass123!
* **Teacher / Judge 2:** judge2@example.com / JudgePass123!
* **Students (student1 to student10):** student1@example.com / StudentPass123!
* **Ready-to-Use Test Access Code:** CS301-2026
