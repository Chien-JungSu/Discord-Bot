from __future__ import annotations

import json
import math
import os
import random
import re
import tempfile
import threading
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

# 固定使用內建零外部依賴的純 Python 字元級 TF-IDF 引擎，避免載入大型科學計算套件消耗容器記憶體；
# 保留下列模組級符號以維持既有呼叫端與測試 100% 向下相容。
TfidfVectorizer = None
cosine_similarity = None
_HAS_SKLEARN: bool = False

COGS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(COGS_DIR)

# 過濾 Discord 使用者 (<@123> / <@!123>)、身分組 (<@&123>) 與頻道 (<#123> / <!#123>) Mention 標籤
MENTION_REGEX = re.compile(r"<(?:@!?|@&|!?#)\d+>")
WHITESPACE_REGEX = re.compile(r"\s+")

EMPTY_INPUT_REPLY = "你什麼都沒講是要我吐槽空氣嗎？請至少打幾個字吧！"

# 萬用萬金油幹話保底池（當 JSON 未提供或清空 fallback_memes 時的預設保底清單）
FALLBACK_MEMES: List[str] = [
    "我的建議是不要聽別人的建議，包括我現在說的這句。",
    "嗯嗯，對對，你說得都對，好棒棒，下次別再說了。",
    "世上無難事，只要肯放棄，馬上就沒事。",
    "關於這個問題，我建議先點一份大辣鹹酥雞冷靜思考，想不出來至少吃飽了。",
    "聽君一席話，如聽一席話，廢話含金量高達百分之百。",
    "沒關係，明天太陽一樣會從東邊升起，不會因為你的煩惱而改道。",
    "你的想法很大膽，但我的大腦記憶體只有 130 MiB，暫時無法解析這波操作。",
    "這件事告訴我們一個道理：凡事只要躺平，就沒有人能絆倒你。",
    "先別急著難過，至少今天的你比明天的你還要年輕一天。",
    "這題太深奧了，建議擲筊問神明，神明笑杯就當作沒發生過。",
    "你說得很有道理，所以我決定把這段話當成今天的背景音樂左耳進右耳出。",
    "遇事不決，量子力學；量子力學救不了你，那就去睡覺。",
    "別問了，問就是「都行、都可以、隨便、看你」。",
    "只要你尷尬的速度夠快，別人就來不及替你感到尷尬。",
    "我掐指一算，你現在最缺的不是答案，是一杯大冰奶幫你順暢一下思緒。",
]


def clean_input_text(raw_text: Optional[str]) -> str:
    """清理輸入文字：移除 Discord Mention 標籤與多餘空白。"""
    if not raw_text:
        return ""
    without_mentions = MENTION_REGEX.sub(" ", raw_text)
    return WHITESPACE_REGEX.sub(" ", without_mentions).strip()


def _resolve_data_path(data_path: str) -> str:
    """依序從目前目錄、專案根目錄與 cogs 目錄解析語料 JSON 路徑。"""
    if not data_path or os.path.isabs(data_path) or os.path.exists(data_path):
        return data_path

    rel_path = data_path[2:] if data_path.startswith(("./", ".\\")) else data_path
    for base_dir in (PROJECT_ROOT, COGS_DIR):
        candidate = os.path.normpath(os.path.join(base_dir, rel_path))
        if os.path.exists(candidate):
            return candidate
    return data_path


class _PurePythonCharTfidf:
    """純 Python 字元級 (1, 2)-gram TF-IDF 引擎（零外部套件依賴，與標準餘弦相似度等價）。"""

    __slots__ = ("min_n", "max_n", "idf", "doc_vectors")

    def __init__(self, ngram_range: Tuple[int, int] = (1, 2)) -> None:
        self.min_n, self.max_n = ngram_range
        self.idf: Dict[str, float] = {}
        self.doc_vectors: List[Dict[str, float]] = []

    def _extract_ngrams(self, text: str) -> List[str]:
        normalized = WHITESPACE_REGEX.sub(" ", text.lower())
        length = len(normalized)
        tokens: List[str] = []
        for n in range(self.min_n, self.max_n + 1):
            if length < n:
                continue
            for idx in range(length - n + 1):
                tokens.append(normalized[idx : idx + n])
        return tokens

    def _to_normalized_tfidf(self, tokens: Sequence[str]) -> Dict[str, float]:
        if not tokens:
            return {}
        counts = Counter(tokens)
        vec: Dict[str, float] = {}
        norm_sq = 0.0
        idf_get = self.idf.get
        for term, tf in counts.items():
            idf_val = idf_get(term)
            if idf_val is None:
                continue
            weight = float(tf) * idf_val
            vec[term] = weight
            norm_sq += weight * weight
        if norm_sq <= 0.0:
            return {}
        inv_norm = 1.0 / math.sqrt(norm_sq)
        for term in vec:
            vec[term] *= inv_norm
        return vec

    def fit(self, corpus: Sequence[str]) -> None:
        doc_tokens = [self._extract_ngrams(doc) for doc in corpus]
        num_docs = len(doc_tokens)
        df: Counter[str] = Counter()
        for tokens in doc_tokens:
            for term in set(tokens):
                df[term] += 1

        self.idf = {
            term: math.log((1.0 + num_docs) / (1.0 + freq)) + 1.0
            for term, freq in df.items()
        }
        self.doc_vectors = [self._to_normalized_tfidf(tokens) for tokens in doc_tokens]

    def similarities(self, query: str) -> List[float]:
        query_vec = self._to_normalized_tfidf(self._extract_ngrams(query))
        if not query_vec:
            return [0.0] * len(self.doc_vectors)
        q_len = len(query_vec)
        q_items = query_vec.items()
        q_get = query_vec.get
        scores: List[float] = []
        for doc_vec in self.doc_vectors:
            dot = 0.0
            if q_len <= len(doc_vec):
                d_get = doc_vec.get
                for term, weight in q_items:
                    other = d_get(term)
                    if other is not None:
                        dot += weight * other
            else:
                for term, weight in doc_vec.items():
                    other = q_get(term)
                    if other is not None:
                        dot += weight * other
            scores.append(dot)
        return scores


class LightweightGanhuaEngine:
    """極致輕量、零 AI 模型依賴的台灣幹話檢索引擎（TF-IDF + 萬用幹話保底池）。"""

    def __init__(self, data_path: str = "memes_data.json") -> None:
        self._lock = threading.RLock()
        self.data_path: str = data_path
        self.resolved_data_path: str = _resolve_data_path(data_path)
        self.categorized_memes: List[Tuple[List[str], List[str]]] = []
        self.fallback_memes: List[str] = list(FALLBACK_MEMES)
        self.corpus_keys: List[str] = []
        self.vectorizer: Optional[Any] = None
        self.tfidf_matrix: Optional[Any] = None
        self._fallback_tfidf: Optional[_PurePythonCharTfidf] = None

        self.reload()

    def reload(self) -> int:
        """重新讀取 JSON 語料庫並重建字元級 TF-IDF 矩陣，回傳載入的主題組數。"""
        with self._lock:
            self.resolved_data_path = _resolve_data_path(self.data_path)
            with open(self.resolved_data_path, "r", encoding="utf-8") as fp:
                payload: Dict[str, Any] = json.load(fp)

            raw_categories = payload.get("categorized_memes", [])
            parsed_categories: List[Tuple[List[str], List[str]]] = []
            for item in raw_categories:
                if not isinstance(item, dict):
                    continue
                keywords = [str(kw).strip() for kw in item.get("keywords", []) if str(kw).strip()]
                replies = [str(rep).strip() for rep in item.get("replies", []) if str(rep).strip()]
                if keywords and replies:
                    parsed_categories.append((keywords, replies))

            raw_fallbacks = payload.get("fallback_memes", [])
            parsed_fallbacks = [str(rep).strip() for rep in raw_fallbacks if str(rep).strip()]

            self.categorized_memes = parsed_categories
            self.fallback_memes = parsed_fallbacks or list(FALLBACK_MEMES)
            self.corpus_keys = [" ".join(keywords) for keywords, _ in self.categorized_memes]

            if not self.corpus_keys:
                self.vectorizer = None
                self.tfidf_matrix = None
                self._fallback_tfidf = None
                return 0

            tfidf_engine = _PurePythonCharTfidf(ngram_range=(1, 2))
            tfidf_engine.fit(self.corpus_keys)
            self._fallback_tfidf = tfidf_engine
            self.vectorizer = None
            self.tfidf_matrix = None

            return len(self.categorized_memes)

    def _compute_similarities(self, cleaned_input: str) -> List[float]:
        """計算輸入字串與所有主題關鍵字的字元級餘弦相似度。"""
        if not self.corpus_keys or self._fallback_tfidf is None:
            return []
        return self._fallback_tfidf.similarities(cleaned_input)

    def match_reply(self, user_input: str, threshold: float = 0.30) -> Optional[str]:
        """清理輸入並檢索分類幹話；命中門檻回傳對應幹話，否則回傳 None。"""
        cleaned = clean_input_text(user_input)
        if not cleaned:
            return None

        with self._lock:
            similarities = self._compute_similarities(cleaned)
            if similarities:
                best_idx = max(range(len(similarities)), key=lambda idx: similarities[idx])
                if similarities[best_idx] >= threshold:
                    candidates = self.categorized_memes[best_idx][1]
                    return random.choice(candidates)
        return None

    def fallback_reply(self) -> str:
        """從萬用幹話保底池隨機抽取一句幹話。"""
        with self._lock:
            pool = self.fallback_memes or FALLBACK_MEMES
            return random.choice(pool)

    def reply(self, user_input: str, threshold: float = 0.30) -> str:
        """清理輸入後進行語意檢索；達門檻回傳對應主題幹話，否則由保底池隨機抽句。"""
        cleaned = clean_input_text(user_input)
        if not cleaned:
            return EMPTY_INPUT_REPLY

        with self._lock:
            matched = self.match_reply(cleaned, threshold=threshold)
            if matched is not None:
                return matched
            return self.fallback_reply()

    def add_categorized_meme(self, keywords: Sequence[str], reply_text: str) -> bool:
        """將新關鍵字組與幹話回覆原子寫入語料 JSON 並即時重載索引。"""
        raw_keywords = [keywords] if isinstance(keywords, str) else list(keywords)
        cleaned_keywords: List[str] = []
        seen_lower: set[str] = set()
        for kw in raw_keywords:
            kw_clean = str(kw).strip()
            if not kw_clean or len(kw_clean) > 40:
                continue
            kw_lower = kw_clean.lower()
            if kw_lower in seen_lower:
                continue
            seen_lower.add(kw_lower)
            cleaned_keywords.append(kw_clean)
            if len(cleaned_keywords) >= 12:
                break

        cleaned_reply = str(reply_text or "").strip()
        if not cleaned_keywords or not cleaned_reply:
            return False

        with self._lock:
            self.resolved_data_path = _resolve_data_path(self.data_path)
            target_path = self.resolved_data_path

            if os.path.exists(target_path):
                with open(target_path, "r", encoding="utf-8") as fp:
                    loaded = json.load(fp)
                payload: Dict[str, Any] = loaded if isinstance(loaded, dict) else {}
            else:
                payload = {}

            raw_categories = payload.get("categorized_memes")
            if not isinstance(raw_categories, list):
                raw_categories = []
            raw_fallbacks = payload.get("fallback_memes")
            if not isinstance(raw_fallbacks, list):
                raw_fallbacks = list(self.fallback_memes)

            payload["categorized_memes"] = raw_categories
            payload["fallback_memes"] = raw_fallbacks

            target_kw_set = {kw.lower() for kw in cleaned_keywords}
            merged = False
            for item in raw_categories:
                if not isinstance(item, dict):
                    continue
                item_keywords = item.get("keywords")
                if not isinstance(item_keywords, list):
                    continue
                existing_kw_set = {str(k).strip().lower() for k in item_keywords if str(k).strip()}
                if existing_kw_set == target_kw_set:
                    existing_replies = item.get("replies")
                    if not isinstance(existing_replies, list):
                        existing_replies = []
                        item["replies"] = existing_replies
                    if cleaned_reply not in [str(r).strip() for r in existing_replies]:
                        existing_replies.append(cleaned_reply)
                    merged = True
                    break

            if not merged:
                raw_categories.append({
                    "keywords": cleaned_keywords,
                    "replies": [cleaned_reply],
                })

            parent_dir = os.path.dirname(os.path.abspath(target_path)) or "."
            os.makedirs(parent_dir, exist_ok=True)
            tmp_path: Optional[str] = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=parent_dir,
                    prefix=".memes_tmp_",
                    suffix=".json",
                    delete=False,
                ) as tmp_fp:
                    tmp_path = tmp_fp.name
                    json.dump(payload, tmp_fp, ensure_ascii=False, indent=2)
                    tmp_fp.write("\n")
                    tmp_fp.flush()
                os.replace(tmp_path, target_path)
            except Exception:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                raise

            self.reload()
            return True

    def random_reply(self) -> str:
        """從所有分類幹話與萬用保底池中隨機抽取一句幹話。"""
        with self._lock:
            pool: List[str] = []
            seen: set[str] = set()
            for _, replies in self.categorized_memes:
                for item in replies:
                    if item not in seen:
                        seen.add(item)
                        pool.append(item)
            for item in self.fallback_memes:
                if item not in seen:
                    seen.add(item)
                    pool.append(item)

            if not pool:
                return random.choice(FALLBACK_MEMES)
            return random.choice(pool)


# 保留相容別名，避免舊有匯入中斷
GanhuaBotEngine = LightweightGanhuaEngine
