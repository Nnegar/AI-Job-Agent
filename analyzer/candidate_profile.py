"""Candidate evidence compiled from configured CVs; never sum CV variants."""
import hashlib
import json
from pathlib import Path
import re

from analyzer.paths import DATA_DIR


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def build_candidate_profile(profile, root=DATA_DIR):
    config = profile.get('qualification_profile', {})
    result = dict(config)
    result['evidence'] = []
    result['conflicts'] = list(config.get('unresolved_facts', []))
    indexed = {}
    language_levels = {}
    for name in config.get('resume_files', []):
        path = (Path(root) / name).resolve()
        if not path.is_relative_to(Path(root).resolve()) or not path.is_file():
            result['conflicts'].append(f'Missing or invalid configured resume: {name}')
            continue
        text = path.read_text(encoding='utf-8-sig')
        section = ''
        for block in re.split(r'\n\s*\n', text):
            block = block.strip()
            if block.startswith('## '):
                section = block[3:].strip().lower()
                continue
            if section == 'languages':
                for language, level in re.findall(r'([A-Za-z]+)\s*:\s*([ABC][12])', block):
                    language_levels.setdefault(language.lower(), set()).add(level)
            if section not in {'professional experience', 'selected technical projects', 'technical skills', 'education'} or len(block) < 35:
                continue
            kind = {'professional experience': 'professional', 'selected technical projects': 'project', 'technical skills': 'skill_claim', 'education': 'education'}[section]
            normalized = ' '.join(block.split())
            identity = hashlib.sha256((kind + normalized.casefold()).encode()).hexdigest()[:16]
            if identity not in indexed:
                indexed[identity] = {'id': identity, 'kind': kind, 'text': normalized, 'sources': []}
            indexed[identity]['sources'].append(name)
    result['evidence'] = list(indexed.values())
    for key in ('languages','work_authorization','confirmed_facts'):
        for name,value in config.get(key,{}).items():
            text=json.dumps({name:value},sort_keys=True,ensure_ascii=False)
            result['evidence'].append({'id':hashlib.sha256((key+text).encode()).hexdigest()[:16],
                'kind':'candidate_fact','text':text,'sources':['qualification_profile.'+key]})
    for language, levels in language_levels.items():
        if len(levels) > 1 and not config.get('languages', {}).get(language, {}).get('source', '').startswith('candidate_confirmed'):
            result['conflicts'].append(f'{language}: conflicting CV proficiency levels {", ".join(sorted(levels))}')
    # Explicit candidate-confirmed durations only. Calendar ranges in CV variants
    # are evidence, not a license to add overlapping employment/project years.
    result['professional_years_confirmed'] = config.get('professional_years_confirmed')
    result['fingerprint'] = fingerprint({'profile': profile, 'compiled': result})
    return result
