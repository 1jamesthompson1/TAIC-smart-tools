/**
 * Fuzzy matching used by the conversation sidebar.
 *
 * @module
 */

function normalise(value: string): string {
  return value
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function editDistance(left: string, right: string): number {
  if (left === right) return 0;
  if (!left.length) return right.length;
  if (!right.length) return left.length;
  let previous = Array.from({ length: right.length + 1 }, (_, index) => index);
  for (let i = 1; i <= left.length; i += 1) {
    const current = [i];
    for (let j = 1; j <= right.length; j += 1) {
      const substitution = previous[j - 1] + (left[i - 1] === right[j - 1] ? 0 : 1);
      current.push(Math.min(current[j - 1] + 1, previous[j] + 1, substitution));
    }
    previous = current;
  }
  return previous[right.length];
}

function tokenMatches(token: string, word: string): boolean {
  if (!token || !word) return false;
  if (word.includes(token) || token.includes(word)) return true;
  if (token.length >= 6) return editDistance(token, word) <= 2;
  if (token.length >= 4) return editDistance(token, word) <= 1;
  return false;
}

/** Match text loosely, tolerating prefixes and small spelling mistakes. */
export function fuzzyMatch(text: string, query: string): boolean {
  const haystack = normalise(text);
  const needle = normalise(query);
  if (!needle) return true;
  if (haystack.includes(needle)) return true;
  const words = haystack.split(" ");
  return needle.split(" ").every((token) => words.some((word) => tokenMatches(token, word)));
}
