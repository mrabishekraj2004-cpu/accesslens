import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { WorkspaceWalkthrough } from "../src/workspace-walkthrough";

describe("workspace recovery walkthrough", () => {
  it("publishes an effective version, opens historical evidence, and blocks the citation after revocation", () => {
    render(<WorkspaceWalkthrough onExit={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Create sample invite" }));
    fireEvent.click(screen.getByRole("button", { name: "Join as Sam" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask as Sam" }));
    expect(screen.getByText("$55 per day", { selector: ".workspace-tour__answer > p strong" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Travel Policy · Version 1\.0/ }));
    expect(screen.getByRole("region", { name: "Exact-version passage" })).toHaveTextContent("Version 1.0");

    fireEvent.click(screen.getByRole("button", { name: /Amina Cole Admin/ }));
    fireEvent.click(screen.getByRole("button", { name: "Draft version 2" }));
    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
    fireEvent.click(screen.getByRole("button", { name: "Simulate refresh failure" }));
    fireEvent.click(screen.getByRole("button", { name: "Retry safe rebuild" }));

    fireEvent.click(screen.getByRole("button", { name: "Sam Rivera Member" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask as Sam" }));
    expect(screen.getByText("$80 per day", { selector: ".workspace-tour__answer > p strong" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Travel Policy · Version 2\.0/ }));
    expect(screen.getByRole("region", { name: "Exact-version passage" })).toHaveTextContent("Version 2.0");

    fireEvent.change(screen.getByLabelText("Answer as of"), { target: { value: "2027-01-15" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask as Sam" }));
    expect(screen.getByText("$55 per day", { selector: ".workspace-tour__answer > p strong" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Travel Policy · Version 1\.0/ }));
    expect(screen.getByRole("region", { name: "Exact-version passage" })).toHaveTextContent("Version 1.0");

    fireEvent.click(screen.getByRole("button", { name: /Amina Cole Admin/ }));
    fireEvent.click(screen.getByRole("button", { name: "Revoke v1 access" }));
    fireEvent.click(screen.getByRole("button", { name: "Sam Rivera Member" }));
    fireEvent.click(screen.getByRole("button", { name: "Recheck earlier citation" }));

    expect(screen.getByText("Source no longer available")).toBeInTheDocument();
    expect(screen.queryByText(/meal allowance is \$55 per day/)).not.toBeInTheDocument();
    expect(screen.queryByText("Travel Policy · Version 1.0")).not.toBeInTheDocument();
  });

  it("pauses answers on a stale index and only resumes after a safe retry", () => {
    render(<WorkspaceWalkthrough onExit={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Create sample invite" }));
    fireEvent.click(screen.getByRole("button", { name: "Join as Sam" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask as Sam" }));
    fireEvent.click(screen.getByRole("button", { name: /Amina Cole Admin/ }));
    fireEvent.click(screen.getByRole("button", { name: "Revoke v1 access" }));

    expect(screen.getByText("stale", { selector: ".workspace-tour__index-state" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ask as Amina" }));
    expect(screen.getByText("Answers paused while the search index is stale")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Simulate refresh failure" }));
    expect(screen.getByText("failed", { selector: ".workspace-tour__index-state" })).toBeInTheDocument();
    expect(screen.getByText(/Answers remain paused/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry safe rebuild" }));
    expect(screen.getByText("ready", { selector: ".workspace-tour__index-state" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sam Rivera Member" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask as Sam" }));
    expect(screen.getByText("Not enough accessible evidence")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Recheck earlier citation" }));
    expect(screen.getByText("Source no longer available")).toBeInTheDocument();
    expect(screen.queryByText(/meal allowance is \$55/)).not.toBeInTheDocument();
  });
});
