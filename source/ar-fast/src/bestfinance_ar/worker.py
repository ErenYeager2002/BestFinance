"""Run the existing durable worker independently of personal agents."""
from . import runtime
from app.worker import main

if __name__ == "__main__":
    main()
