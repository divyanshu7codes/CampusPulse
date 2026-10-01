"""Shared test configuration, loaded before any test module imports the app."""
import os

# Tests never send real email: verification messages go to app.email.MEMORY_OUTBOX.
os.environ["EMAIL_BACKEND"] = "memory"
