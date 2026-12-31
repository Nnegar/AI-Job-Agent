LLM_CONFIG = {
    "provider": "openrouter",

    # Common generation settings.
    "temperature": 0.2,

    # =========================================================
    # Stage 1
    # =========================================================
    #
    # Stage 1 is JOB-ONLY intelligence.
    # It uses free OpenRouter models.
    #
    # IMPORTANT:
    # - Each model is attempted at most once for a job.
    # - The last successful model is tried first on the next job.
    # - The client never retries the same model for the same job.
    # - stage1_max_requests_per_job is a HARD per-job cap.
    #

    "stage1_max_requests_per_job": 5,
    "stage1_max_requests_per_day": 950,
    "stage1_max_requests_per_minute": 18,
    "stage1_max_output_tokens": 4000,

    # If every configured model is temporarily cooling down,
    # wait this long at most before stopping the current run.
    "stage1_max_wait_for_models_seconds": 120,

    "stage1_models": [

        # =========================================================
        # PRIMARY STAGE 1 MODELS
        #
        # High-capability models with strict JSON schema support.
        # =========================================================

        {
            "name": "google/gemma-4-31b-it",
            "structured_output": "json_schema",
            "enabled": True,
        },

        {
            "name": "deepseek/deepseek-v4-flash-0731",
            "structured_output": "json_schema",
            "enabled": True,
        },

        # =========================================================
        # RELIABLE FALLBACK MODELS
        #
        # Fast, low-cost fallback models with native JSON support
        # used when primary models are temporarily rate-limited,
        # cooling down, or encounter provider issues.
        # =========================================================

        {
            "name": "openai/gpt-4.1-mini",
            "structured_output": "json_schema",
            "enabled": True,
        },

        {
            "name": "openai/gpt-4.1-nano",
            "structured_output": "json_schema",
            "enabled": True,
        },

        {
            "name": "google/gemini-3.7-flash",
            "structured_output": "json_schema",
            "enabled": True,
        },
    ],
    # =========================================================
    # Stage 2
    # =========================================================
    #
    # Candidate matching / CV selection / deeper analysis.
    # Paid but inexpensive compared with frontier models.
    #
    # Stage 2 is NOT used by Stage 1.
    #
    "stage2_max_requests_per_job": 3,
    "stage2_max_requests_per_day": 300,
    "stage2_max_requests_per_minute": 15,
    "stage2_max_output_tokens": 2000,

    "stage2_models": [
        {
            "name": "openai/gpt-4.1-mini",
            "structured_output": "json_schema",
        },
        {
            "name": "openai/gpt-4.1-nano",
            "structured_output": "json_schema",
        },
        {
            "name": "google/gemini-3.7-flash",
            "structured_output": "json_schema",
        },
    ],
}


LLM_RUNTIME_CONFIG = {
    # Persistent runtime state.
    # Add runtime/stage1_runtime.json to .gitignore.
    "state_path": "runtime/stage1_runtime.json",

    # Keep a safety margin below OpenRouter's current
    # 20 requests/minute free-model limit.
    "requests_per_minute": 18,
    
    # Stop trying more models for the current job after
    # this many consecutive upstream 429 responses.
    "max_consecutive_rate_limits": 2,

    # Keep a safety margin below the 1,000/day ceiling.
    "daily_request_limit": 950,

    # Model-specific cooldowns.
    "rate_limit_cooldown_seconds": 90,
    "temporary_error_cooldown_seconds": 45,
    "output_error_cooldown_seconds": 120,
    "unavailable_model_cooldown_seconds": 3600,
}


LLM_STAGE2_RUNTIME_CONFIG = {
    # Persistent runtime state for Stage 2.
    "state_path": "runtime/stage2_runtime.json",

    # Rate limits for paid Stage 2 models.
    "requests_per_minute": 15,
    "max_consecutive_rate_limits": 2,
    "daily_request_limit": 300,

    # Cooldown settings.
    "rate_limit_cooldown_seconds": 60,
    "temporary_error_cooldown_seconds": 30,
    "output_error_cooldown_seconds": 90,
    "unavailable_model_cooldown_seconds": 1800,
}

