/** Recognize Cortex's stored Jev boilerplate without splitting quoted titles. */
function storedAssessment(evidence: string) {
  const match = /^Jev judged that '[\s\S]*' (?:implements|depends on|decided in|references|related to) '[\s\S]*' \(probability (\d{1,3})%(?:, model [^)\r\n]+)?\)\.(?: Explicit references: ([\s\S]+))?$/.exec(evidence.trim());
  if (!match || Number(match[1]) > 100) return null;
  return { confidence: Number(match[1]), references: match[2]?.trim() };
}

export function jevAssessment(evidence: string | null, confidence?: unknown) {
  if (!evidence) return null;
  const stored = storedAssessment(evidence);
  if (!stored) return null;
  return {
    ...stored,
    confidence: typeof confidence === "number" && Number.isFinite(confidence) && confidence >= 0 && confidence <= 1
      ? Math.round(confidence * 100)
      : stored.confidence,
  };
}

export function JevAssessment({ assessment, compact = false }: {
  assessment: NonNullable<ReturnType<typeof jevAssessment>>;
  compact?: boolean;
}) {
  // Review cards already show endpoints, relationship, and confidence.
  if (compact && !assessment.references) return null;
  return (
    <section aria-label="Jev assessment" className={compact ? "mt-2" : ""}>
      {!compact ? <>
        <div className="flex flex-wrap items-baseline justify-between gap-2 text-xs text-muted">
          <h3 className="font-medium">Jev assessment</h3>
          <span>{assessment.confidence}% confidence</span>
        </div>
        <p className="mt-2 text-xs leading-5 text-muted">Review the linked artifacts to verify this connection.</p>
      </> : null}
      {assessment.references ? <details className="mt-2 text-xs text-muted">
        <summary className="min-h-8 cursor-pointer">Reference matches</summary>
        <p className="mt-1 whitespace-pre-wrap break-words leading-5">{assessment.references}</p>
      </details> : null}
    </section>
  );
}
