import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppSidebar } from "@/components/navigation/app-sidebar";
import {
  GraphIcon,
  HomeIcon,
  ManageIcon,
  ReviewIcon,
} from "@/components/navigation/sidebar-icons";

const primaryLinks = [
  { label: "Home", href: "/workspaces/demo", icon: HomeIcon, exact: true },
  { label: "Graph", href: "/workspaces/demo/graph", icon: GraphIcon },
  {
    label: "Review",
    href: "/workspaces/demo/review",
    icon: ReviewIcon,
    badge: 3,
  },
];

const baseProps = {
  productLabel: "Cortex",
  workspace: {
    id: "demo",
    label: "Demo project",
    options: [
      { id: "demo", label: "Demo project", detail: "OWNER", href: "/workspaces/demo" },
      { id: "platform", label: "Platform", detail: "EDITOR", href: "/workspaces/platform" },
    ],
    createHref: "/workspaces/new",
  },
  account: {
    label: "Ada Lovelace",
    detail: "ada@example.com",
    href: "/account",
  },
  primaryLinks,
  secondaryLinks: [
    {
      label: "Workspace settings",
      href: "/workspaces/demo/manage",
      icon: ManageIcon,
    },
  ],
};

describe("AppSidebar", () => {
  it("renders configured links and identifies the active route", () => {
    render(
      <AppSidebar {...baseProps} activePath="/workspaces/demo/graph" />,
    );

    expect(screen.getByRole("link", { name: "Graph" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Home" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(screen.getByRole("link", { name: /Review/ })).toHaveTextContent("3");
    expect(
      screen.getByRole("button", {
        name: "Switch workspace. Current workspace: Demo project",
      }),
    ).not.toHaveAttribute("title");
    expect(
      screen.getByRole("heading", { name: "Recents" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/conversations will appear here/i),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Workspace settings" }),
    ).toHaveAttribute("href", "/workspaces/demo/manage");
  });

  it("opens an in-sidebar workspace menu", async () => {
    const user = userEvent.setup();
    render(<AppSidebar {...baseProps} activePath="/workspaces/demo" />);
    await user.click(screen.getByRole("button", { name: "Switch workspace. Current workspace: Demo project" }));
    expect(screen.getByRole("navigation", { name: "Workspaces" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Demo project/i })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: /Platform/i })).toHaveAttribute("href", "/workspaces/platform");
    expect(screen.getByRole("link", { name: /New workspace/i })).toHaveAttribute("href", "/workspaces/new");
  });

  it("closes the workspace menu with Escape", async () => {
    const user = userEvent.setup();
    render(<AppSidebar {...baseProps} activePath="/workspaces/demo" />);
    const trigger = screen.getByRole("button", { name: /switch workspace/i });
    await user.click(trigger);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("navigation", { name: "Workspaces" })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("does not activate Home for a nested workspace route", () => {
    render(
      <AppSidebar {...baseProps} activePath="/workspaces/demo/review" />,
    );

    expect(screen.getByRole("link", { name: "Home" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(screen.getByRole("link", { name: /Review/ })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("selects a recent conversation", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const onNewConversation = vi.fn();
    render(
      <AppSidebar
        {...baseProps}
        activePath="/workspaces/demo"
        onNewConversation={onNewConversation}
        recentConversations={[
          {
            id: "conversation-1",
            label: "Why was Neo4j selected?",
            isActive: true,
            onSelect,
          },
        ]}
      />,
    );

    const conversation = screen.getByRole("button", {
      name: "Why was Neo4j selected?",
    });
    expect(conversation).toHaveAttribute("aria-current", "page");
    await user.click(conversation);
    expect(onSelect).toHaveBeenCalledOnce();

    const recents = screen
      .getByRole("heading", { name: "Recents" })
      .closest("section");
    expect(recents).not.toBeNull();
    const newConversation = within(recents as HTMLElement).getByRole("button", {
      name: "Start new conversation",
    });
    expect(newConversation).toHaveAttribute("title", "New conversation");
    await user.click(newConversation);
    expect(onNewConversation).toHaveBeenCalledOnce();
  });
});


describe("mobile workspace navigation", () => {
  const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, "showModal");
  const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, "close");
  let desktop: boolean;
  let subscribers: Set<() => void>;

  beforeEach(() => {
    desktop = false;
    subscribers = new Set();
    vi.stubGlobal("matchMedia", vi.fn(() => ({
      get matches() { return desktop; },
      addEventListener: (_: string, listener: () => void) => subscribers.add(listener),
      removeEventListener: (_: string, listener: () => void) => subscribers.delete(listener),
    })));
    Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value: function (this: HTMLDialogElement) {
      this.setAttribute("open", "");
    } });
    Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value: function (this: HTMLDialogElement) {
      this.removeAttribute("open");
      this.dispatchEvent(new Event("close"));
    } });
  });

  afterEach(() => {
    for (const [name, descriptor] of [["showModal", originalShowModal], ["close", originalClose]] as const) {
      if (descriptor) Object.defineProperty(HTMLDialogElement.prototype, name, descriptor);
      else Reflect.deleteProperty(HTMLDialogElement.prototype, name);
    }
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.style.overflow = "";
  });

  it("mounts one sidebar and closes the drawer when resized to desktop", () => {
    const { container } = render(<AppSidebar {...baseProps} activePath="/workspaces/demo" />);
    expect(container.querySelectorAll("aside button")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Open workspace navigation" }));
    expect(screen.getAllByRole("button", { name: /switch workspace/i })).toHaveLength(1);
    expect(container.querySelectorAll("aside button")).toHaveLength(0);
    act(() => {
      desktop = true;
      subscribers.forEach((listener) => listener());
    });
    expect(container.querySelector("dialog")).not.toHaveAttribute("open");
    expect(container.querySelectorAll("aside button")).toHaveLength(1);
    act(() => {
      desktop = false;
      subscribers.forEach((listener) => listener());
    });
    fireEvent.click(screen.getByRole("button", { name: "Open workspace navigation" }));
    expect(screen.getAllByRole("button", { name: /switch workspace/i })).toHaveLength(1);
  });

  it("keeps the picker open, dismisses on selection, and preserves other scroll locks", () => {
    const onSelect = vi.fn();
    document.body.style.overflow = "auto";
    render(<AppSidebar {...baseProps} activePath="/workspaces/demo"
      recentConversations={[{ id: "one", label: "First conversation", isActive: true, onSelect }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Open workspace navigation" }));
    expect(document.body.style.overflow).toBe("auto");
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: /switch workspace/i }));
    expect(dialog).toHaveAttribute("open");
    expect(within(dialog).getByRole("navigation", { name: "Workspaces" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("region", { name: "Recent conversations" })).toBeNull();
    expect(within(dialog).getByRole("navigation", { name: "Recent conversations" })).toBeInTheDocument();
    document.body.style.overflow = "hidden";
    fireEvent.click(within(dialog).getByRole("button", { name: "First conversation" }));
    expect(onSelect).toHaveBeenCalledOnce();
    expect(dialog).not.toHaveAttribute("open");
    expect(document.body.style.overflow).toBe("hidden");
  });
});
