/** User-facing labels for sentiment values returned by the API.
 *
 * The API and analytics pipeline continue to use the internal values
 * ``positive``, ``neutral`` and ``negative``. This module only controls how
 * those values are displayed, so classification and filtering stay unchanged.
 */
export type SentimentValue = "positive" | "neutral" | "negative";

const SENTIMENT_DISPLAY_LABELS: Record<string, string> = {
  positive: "Positive",
  neutral: "Neutral",
  negative: "Needs Improvement",
};

export function sentimentDisplayLabel(label: string): string {
  return SENTIMENT_DISPLAY_LABELS[label] ?? label;
}
