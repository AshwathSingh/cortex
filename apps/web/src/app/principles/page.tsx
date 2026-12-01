import type { Metadata } from "next";

import { MarketingLayout } from "@/components/marketing/marketing-layout";
import { PageHeader } from "@/components/ui/page-layout";

export const metadata: Metadata = {
  title: "Principles | Cortex",
  description:
    "Evidence you can inspect, decisions made by people, and clear boundaries around shared project memory.",
};

const principles = [
  {
    title: "Keep the source close.",
    description:
      "Project context should be something you can check. Inspect imported content and follow links to the original wherever available.",
  },
  {
    title: "Leave judgment to people.",
    description:
      "Cortex flags items that may need attention and explains why. Your team decides what to trust and what to change.",
  },
  {
    title: "Make access deliberate.",
    description:
      "You choose what comes into a workspace. Membership and permissions determine who can view sources and manage them.",
  },
  {
    title: "Be clear about the limits.",
    description:
      "Sync failures, missing context, and preview features should be visible. A confident interface should never imply evidence that isn’t there.",
  },
];

export default function PrinciplesPage() {
  return (
    <MarketingLayout activePage="Principles">
      <PageHeader
        headingId="principles-title"
        title="Memory you can trust."
        description="Cortex is built to help teams understand their project history. These principles guide what we build and how it should work."
      />
      <div className="mt-10 divide-y divide-border/25">
        {principles.map((principle) => (
          <section
            key={principle.title}
            className="grid gap-3 py-7 sm:grid-cols-[15rem_1fr] sm:gap-8"
          >
            <h2 className="text-lg font-medium tracking-[-0.02em]">
              {principle.title}
            </h2>
            <p className="max-w-xl text-base leading-7 text-muted">
              {principle.description}
            </p>
          </section>
        ))}
      </div>
    </MarketingLayout>
  );
}
