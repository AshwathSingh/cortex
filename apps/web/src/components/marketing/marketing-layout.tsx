import Link from "next/link";
import type { ReactNode } from "react";

import { SiteHeader, type MarketingPage } from "@/components/marketing/site-header";
import { buttonClassName } from "@/components/ui/button";

export function MarketingLayout({
  activePage,
  children,
}: {
  activePage: MarketingPage;
  children: ReactNode;
}) {
  return (
    <>
      <SiteHeader activePage={activePage} />
      <main className="mx-auto max-w-[64rem] px-[var(--cortex-page-gutter)] pb-12 pt-12 sm:pt-16">
        {children}
        <div className="mt-14 flex flex-wrap items-center justify-between gap-6 border-t border-border/25 pt-8">
          <Link
            href={activePage === "Product" ? "/principles" : "/product"}
            className="inline-flex min-h-11 items-center rounded-md text-sm text-muted transition-colors hover:text-foreground"
          >
            {activePage === "Product"
              ? "Our principles"
              : "Explore the product"}{" "}
            <span aria-hidden="true" className="ml-2">
              →
            </span>
          </Link>
          <Link
            href="/signup"
            className={buttonClassName({ variant: "primary", size: "large" })}
          >
            Create your account
          </Link>
        </div>
      </main>
    </>
  );
}
