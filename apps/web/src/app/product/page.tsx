import type { Metadata } from "next";

import { MarketingLayout } from "@/components/marketing/marketing-layout";
import { ProductWalkthrough } from "@/components/marketing/product-walkthrough";
import { PageHeader } from "@/components/ui/page-layout";

export const metadata: Metadata = {
  title: "Product | Cortex",
  description:
    "Bring project sources together, explore their connections, and review the evidence with your team.",
};

export default function ProductPage() {
  return (
    <MarketingLayout activePage="Product">
      <PageHeader
        headingId="product-title"
        title="Keep your project in context."
        description="Cortex brings your team’s repositories, conversations, and documents into a shared workspace. Find what happened, explore how it connects, and read the source behind it."
      />
      <section aria-labelledby="workflow-title" className="mt-12">
        <h2
          id="workflow-title"
          className="text-xl font-semibold tracking-[-0.025em]"
        >
          Three places to start
        </h2>
        <p className="mt-2 text-sm leading-6 text-muted">
          Create a workspace, add a source, then explore it with your team.
        </p>
        <ProductWalkthrough />
      </section>
      <details className="mt-6 text-sm leading-6 text-muted">
        <summary className="w-fit cursor-pointer rounded-sm py-2 font-medium transition-colors hover:text-foreground">
          What’s available today?
        </summary>
        <p className="mt-2 max-w-2xl">
          Connect GitHub, Slack, or Discord, or upload PDF, Word, and text
          documents. Explore the graph and review flagged items. The assistant
          currently shows sample responses; project-grounded answers are planned.
          Automatic relationship suggestions require a configured connection
          agent. Uploaded files are indexed as text; the originals are not retained.
        </p>
      </details>
    </MarketingLayout>
  );
}
