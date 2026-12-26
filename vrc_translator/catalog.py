"""Pinned, auditable translation distributions. No implicit model substitution."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Variant:
    key: str
    family: str
    quant: str
    repo: str
    revision: str
    filename: str
    size: int

FAMILIES = {
    'hy-mt3-1.8b': 'Hy-MT3-1.8B（低遅延・推奨）',
    'hy-mt3-7b': 'Hy-MT3-7B',
    'plamo-3-translate-2b': 'PLaMo 3 Translate 2B',
    'plamo-3-translate-8b': 'PLaMo 3 Translate 8B',
    'hy-mt2-1.8b': 'Hy-MT2-1.8B（低遅延・推奨）',
    'hy-mt2-7b': 'Hy-MT2-7B',
    'translategemma-4b': 'TranslateGemma-4B',
    'qwen3.5-9b': 'Qwen3.5-9B',
    'qwen3-4b': 'Qwen3 4B（従来版）',
    'qwen2.5-3b': 'Qwen2.5 3B（従来版）',
}
VARIANTS = {}
def register(family, repo, revision, items):
    for quant, filename, size in items:
        key = family if family in ('qwen3-4b', 'qwen2.5-3b') else family + '-' + quant.lower()
        VARIANTS[key] = Variant(key, family, quant, repo, revision, filename, size)

register('hy-mt3-1.8b', 'tencent/Hy-MT3-1.8B-GGUF', '02969629feae5b30a9c084179517a5de188f8862', [
    ('Q4_K_M', 'Hy-MT3-1.8B-Q4_K_M.gguf', 1348432160),
    ('Q8_0', 'Hy-MT3-1.8B-Q8_0.gguf', 1908528448)])
register('hy-mt3-7b', 'tencent/Hy-MT3-7B-GGUF', '4447cb3fa166b0a9b7219fe942a7fa979ac46423', [
    ('IQ2', 'Hy-MT3-7B-IQ2.gguf', 3868365664),
    ('Q4_K_M', 'Hy-MT3-7B-Q4_K_M.gguf', 5145531232),
    ('Q8_0', 'Hy-MT3-7B-Q8_0.gguf', 8725748608)])
register('plamo-3-translate-2b', 'pfnet/plamo-3-translate-2b-GGUF', '784723518cc5a92bdca184a79b4b9934c9543b2d', [
    ('Q4_K_M', 'plamo-3-translate-2b-Q4_K_M.gguf', 1807203040)])
register('plamo-3-translate-8b', 'pfnet/plamo-3-translate-8b-GGUF', 'ac627e5679d01c716bddea731fa310a1b57f1d43', [
    ('Q4_K_M', 'plamo-3-translate-8b-Q4_K_M.gguf', 5280445728)])
register('hy-mt2-1.8b', 'tencent/Hy-MT2-1.8B-GGUF', 'a0c709d9fac510f2c807aa3af52872340dc37a4a', [
    ('Q8_0', 'Hy-MT2-1.8B-Q8_0.gguf', 1908528192),
    ('Q6_K', 'Hy-MT2-1.8B-Q6_K.gguf', 1474785120),
    ('Q4_K_M', 'Hy-MT2-1.8B-Q4_K_M.gguf', 1133080448)])
register('hy-mt2-7b', 'tencent/Hy-MT2-7B-GGUF', 'ab8472660ac61fac25f1af43fac2599d52a8a775', [
    ('Q4_K_M', 'Hy-MT2-7B-Q4_K_M.gguf', 4624648896)])
register('translategemma-4b', 'mradermacher/translategemma-4b-it-GGUF', '35a7486e128b19642cdc72d7b91b21ba388aaf42', [
    ('Q8_0', 'translategemma-4b-it.Q8_0.gguf', 4130417920),
    ('Q6_K', 'translategemma-4b-it.Q6_K.gguf', 3190755840),
    ('Q4_K_M', 'translategemma-4b-it.Q4_K_M.gguf', 2489909760)])
register('qwen3.5-9b', 'unsloth/Qwen3.5-9B-GGUF', '3885219b6810b007914f3a7950a8d1b469d598a5', [
    ('Q3_K_S', 'Qwen3.5-9B-Q3_K_S.gguf', 4316865760),
    ('Q3_K_M', 'Qwen3.5-9B-Q3_K_M.gguf', 4673643744),
    ('Q4_K_M', 'Qwen3.5-9B-Q4_K_M.gguf', 5680522464),
    ('UD-IQ3_XXS', 'Qwen3.5-9B-UD-IQ3_XXS.gguf', 4016235744)])
register('qwen3-4b', 'lmstudio-community/Qwen3-4B-Instruct-2507-GGUF', '4edb920b6f14e3b9284d4502a6485103d72cde05', [
    ('Q4_K_M', 'Qwen3-4B-Instruct-2507-Q4_K_M.gguf', 2497280448)])
register('qwen2.5-3b', 'Qwen/Qwen2.5-3B-Instruct-GGUF', '7dabda4d13d513e3e842b20f0d435c732f172cbe', [
    ('Q4_K_M', 'qwen2.5-3b-instruct-q4_k_m.gguf', 2104938496)])

DEFAULTS = {family: next(v.key for v in VARIANTS.values() if v.family == family) for family in FAMILIES}
DEFAULTS['qwen3.5-9b'] = 'qwen3.5-9b-q3_k_m'
def variants_for(family):
    return {v.key: f'{v.quant} · {v.size / 1e9:.2f} GB' for v in VARIANTS.values() if v.family == family}
