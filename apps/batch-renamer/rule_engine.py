from collections import Counter
from datetime import datetime

from engine import apply_rule, key


class RuleEngine:
    def __init__(self, rules, today=None):
        self.rules = [rule for rule in rules if rule.get('enabled', True)]
        self.today = today or datetime.now()
        self.counts = Counter()

    def name(self, path):
        stem = path.stem
        common = self.counts[None]
        folder = key(path.parent)
        local = self.counts[folder]
        self.counts[None] += 1
        self.counts[folder] += 1
        for rule in self.rules:
            index = local if rule.get('per_folder') else common
            stem = apply_rule(path, stem, index, dict(rule, _today=self.today))
        if not stem:
            raise ValueError('空の名前')
        return stem + path.suffix


def legacy_rules(config):
    rules = []
    if config['mode'] != 'なし':
        rules.append({k: config[k] for k in ('mode', 'a', 'b', 'case')})
    if config['number']:
        rules.append({k: config[k] for k in (
            'number', 'start', 'step', 'digits', 'sep', 'front', 'keep', 'number_text', 'per_folder'
        )})
    if config['date']:
        rules.append({k: config[k] for k in (
            'date', 'datekind', 'custom', 'format', 'datesep', 'datefront'
        )})
    return rules
