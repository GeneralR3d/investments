# The command to run the app
run:
	uv run streamlit run app.py

# Optional: A command to clean up cache files
clean:
	rm -rf __pycache__
	rm -rf .pytest_cache
