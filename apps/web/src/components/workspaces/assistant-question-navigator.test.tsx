import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AssistantQuestionNavigator } from "./assistant-question-navigator";

const questions = [
  { id: "one", question: "How is templating used in the frontend?" },
  { id: "two", question: "How exactly does it operate?" },
];

const longQuestions = [...questions, ...Array.from({ length: 4 }, (_, index) => ({ id: `extra-${index}`, question: `Other topic ${index}` }))];

describe("AssistantQuestionNavigator", () => {
  it("opens short conversations directly on a question without an unnecessary search field", async () => {
    const user = userEvent.setup();
    render(<AssistantQuestionNavigator questions={questions} onSelect={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Jump to question (2)" }));
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: questions[0].question })).toHaveFocus();
  });

  it("matches multiple search terms regardless of their order", async () => {
    const user = userEvent.setup();
    render(<AssistantQuestionNavigator questions={longQuestions} onSelect={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Jump to question (6)" }));
    await user.type(screen.getByRole("searchbox"), "frontend templating");
    expect(screen.getByRole("button", { name: questions[0].question })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: questions[1].question })).not.toBeInTheDocument();
  });
  it("filters questions, preserves numbering, and selects the original turn", async () => {
    const user = userEvent.setup();
    const select = vi.fn();
    render(<AssistantQuestionNavigator questions={longQuestions} onSelect={select} />);
    await user.click(screen.getByRole("button", { name: "Jump to question (6)" }));
    const search = screen.getByRole("searchbox", { name: "Find a question" });
    expect(search).toHaveFocus();
    await user.type(search, "EXACTLY");
    expect(screen.queryByRole("button", { name: questions[0].question })).not.toBeInTheDocument();
    expect(screen.getByText("1 of 6 questions")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: questions[1].question }));
    expect(select).toHaveBeenCalledWith("two");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("navigates with arrow keys and restores trigger focus with Escape", async () => {
    const user = userEvent.setup();
    render(<AssistantQuestionNavigator questions={questions} onSelect={vi.fn()} />);
    const trigger = screen.getByRole("button", { name: "Jump to question (2)" });
    await user.click(trigger);
    await user.keyboard("{ArrowDown}{End}");
    expect(screen.getByRole("button", { name: questions[1].question })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("button", { name: questions[0].question })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(trigger).toHaveFocus();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("handles no matches and dismisses without stealing outside focus", async () => {
    const user = userEvent.setup();
    render(<><AssistantQuestionNavigator questions={longQuestions} onSelect={vi.fn()} /><button>Outside</button></>);
    await user.click(screen.getByRole("button", { name: "Jump to question (6)" }));
    await user.type(screen.getByRole("searchbox"), "unknown");
    expect(screen.getByRole("status")).toHaveTextContent("No matching questions");
    await user.click(screen.getByRole("button", { name: "Outside" }));
    expect(screen.getByRole("button", { name: "Outside" })).toHaveFocus();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Jump to question (6)" }));
    expect(screen.getByRole("searchbox")).toHaveValue("");
    fireEvent.resize(window);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
