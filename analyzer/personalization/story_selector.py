import yaml

from analyzer.paths import PERSONAL_PROFILE_PATH as PROFILE_PATH


# Used when the profile has no story rule for a job category.
DEFAULT_RULE = "default"


def select_personal_context(job_category):
    with PROFILE_PATH.open(encoding="utf-8") as file:
        profile = yaml.safe_load(file)

    if not isinstance(profile, dict):
        raise ValueError("Invalid personal profile")

    story_rules = profile.get("story_rules") or {}
    rules = story_rules.get(job_category) or story_rules.get(DEFAULT_RULE) or {}

    selected_stories = {}

    for section, story_names in rules.items():

        available_stories = profile.get(section, {})

        if not isinstance(available_stories, dict):
            raise ValueError(
                f"Expected a dictionary in {section}"
            )

        selected_stories[section] = {
            name: available_stories[name]
            for name in story_names
            if name in available_stories
        }

    return {
        "name": profile["identity"]["name"],
        
        "contact": profile["identity"].get("contact", {}),

        "stories": yaml.safe_dump(
            selected_stories,
            allow_unicode=True,
            sort_keys=False,
        ),

        "selected_keys": {
            section: list(stories.keys())
            for section, stories in selected_stories.items()
        },
    }
