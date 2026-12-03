import Link from "next/link";
import type { ReactNode } from "react";

const contentWidths = {
  default: "max-w-[64rem]",
  form: "max-w-[38rem]",
} as const;

export function PageShell({
  children,
  width = "default",
}: {
  children: ReactNode;
  width?: keyof typeof contentWidths;
}) {
  return (
    <main className="min-h-screen px-[var(--cortex-page-gutter)] py-6 sm:py-8">
      <div className={`mx-auto w-full ${contentWidths[width]}`}>{children}</div>
    </main>
  );
}

export function PageHeader({
  action,
  backHref,
  backLabel,
  description,
  eyebrow,
  headingId,
  title,
}: {
  action?: ReactNode;
  backHref?: string;
  backLabel?: string;
  description: ReactNode;
  eyebrow?: ReactNode;
  headingId: string;
  title: ReactNode;
}) {
  const backLink =
    backHref && backLabel ? { href: backHref, label: backLabel } : null;

  return (
    <>
      {backLink ? (
        <Link
          href={backLink.href}
          className="text-sm font-medium text-muted transition-colors hover:text-foreground"
        >
          ← {backLink.label}
        </Link>
      ) : null}

      <header
        className={`${backLink ? "mt-5 " : ""}flex flex-wrap items-start justify-between gap-4`}
      >
        <div className="min-w-0">
          {eyebrow ? (
            <p className="text-xs font-medium text-subtle">{eyebrow}</p>
          ) : null}
          <h1
            id={headingId}
            className={`${eyebrow ? "mt-1 " : ""}text-xl font-semibold leading-8 tracking-[-0.025em] sm:text-2xl`}
          >
            {title}
          </h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted">
            {description}
          </p>
        </div>
        {action}
      </header>
    </>
  );
}
