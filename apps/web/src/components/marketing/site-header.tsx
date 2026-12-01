import Link from "next/link";

const primaryLinks = [
  { href: "/product", label: "Product" },
  { href: "/principles", label: "Principles" },
] as const;

export type MarketingPage = (typeof primaryLinks)[number]["label"];

/**
 * Shared public navigation, with a second row of page links on small screens.
 */
export function SiteHeader({
  activePage,
}: {
  activePage?: MarketingPage;
}) {
  return (
    <header className="mx-auto max-w-[var(--cortex-content-width)] px-[var(--cortex-page-gutter)] pt-3 sm:pt-4">
      <nav
        aria-label="Primary navigation"
        className="grid min-h-16 grid-cols-[auto_1fr] items-center gap-x-2 border-b border-border/30 sm:gap-x-5 lg:grid-cols-[1fr_auto_1fr]"
      >
        <Link
          href="/"
          aria-label="Cortex home"
          className="flex min-h-11 items-center rounded-md text-[1.35rem] font-semibold tracking-[-0.025em] text-foreground transition-colors hover:text-accent-bright"
        >
          Cortex
        </Link>

        <div className="order-3 col-span-2 flex items-center justify-center gap-1 border-t border-border/15 py-1 lg:order-none lg:col-span-1 lg:border-0 lg:py-0">
          {primaryLinks.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              aria-current={activePage === link.label ? "page" : undefined}
              className="flex min-h-11 items-center rounded-lg px-4 text-[0.95rem] font-medium text-muted transition-colors hover:bg-surface-raised hover:text-foreground aria-[current=page]:text-foreground"
            >
              {link.label}
            </Link>
          ))}
        </div>

        <div className="ml-auto flex items-center gap-2 sm:gap-3 lg:ml-0 lg:justify-self-end">
          <Link
            href="/login"
            className="flex min-h-11 items-center justify-center whitespace-nowrap rounded-md px-2 text-sm font-medium text-muted transition-colors hover:text-foreground sm:px-4 sm:text-[0.95rem]"
          >
            Log in
          </Link>
          <Link
            href="/signup"
            className="flex min-h-11 items-center justify-center whitespace-nowrap rounded-control bg-accent px-3 text-sm font-semibold text-foreground transition-colors hover:bg-accent-hover sm:px-5 sm:text-[0.95rem]"
          >
            Create account
          </Link>
        </div>
      </nav>
    </header>
  );
}
