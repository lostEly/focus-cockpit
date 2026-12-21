import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SamplesGallery } from "../samples/SamplesGallery";

describe("Design samples gallery (Graphite Quiet v2)", () => {
  it("defaults to Graphite Quiet and switches cleanly across all 3 options", () => {
    const { container } = render(<SamplesGallery />);
    const root = container.querySelector("[data-sample-theme]");
    expect(root).toHaveAttribute("data-sample-theme", "graphite-quiet");
    expect(root).toHaveAttribute("data-sample-mode", "dark");

    fireEvent.click(screen.getByRole("button", { name: /1\. Nordic Paper/i }));
    expect(root).toHaveAttribute("data-sample-theme", "nordic-paper");
    expect(root).toHaveAttribute("data-sample-mode", "light");

    fireEvent.click(
      screen.getByRole("button", { name: /3\. Editorial Ledger/i }),
    );
    expect(root).toHaveAttribute("data-sample-theme", "editorial-ledger");
    expect(root).toHaveAttribute("data-sample-mode", "light");
  });

  it("distinguishes agent terminal links from external links with named SourceTags and WorkstreamTags", () => {
    render(<SamplesGallery initialTheme="graphite-quiet" />);

    const sidebar = screen.getByRole("complementary", {
      name: "Sample Focus Cockpit sidebar",
    });

    // Queue groups
    expect(within(sidebar).getByText("Needs attention")).toBeInTheDocument();
    expect(within(sidebar).getByText("In PAY-412")).toBeInTheDocument();

    // Named source tags (not icons alone)
    expect(within(sidebar).getAllByText("Claude").length).toBeGreaterThan(0);
    expect(within(sidebar).getAllByText("Slack").length).toBeGreaterThan(0);
    expect(within(sidebar).getAllByText("Sentry").length).toBeGreaterThan(0);
    expect(within(sidebar).getAllByText("GitHub").length).toBeGreaterThan(0);

    // Claude agent link uses terminal:// URI distinct from Slack https:// URI
    const claudeLink = within(sidebar).getByRole("link", {
      name: /Approve Gradle retry test run in payment-gateway/i,
    });
    expect(claudeLink).toHaveAttribute(
      "href",
      expect.stringContaining("terminal://"),
    );

    const slackLink = within(sidebar).getByRole("link", {
      name: /Confirm Kafka prod TTL for @Olga/i,
    });
    expect(slackLink).toHaveAttribute(
      "href",
      expect.stringContaining("https://acme.slack.com"),
    );

    // Clicking a WorkstreamTag highlights the corresponding Radar card
    const refTag = within(sidebar).getAllByRole("button", { name: "REF-204" })[0];
    fireEvent.click(refTag);
    const board = screen.getByRole("region", {
      name: "Sample workstreams board",
    });
    expect(
      within(board).getByRole("button", { name: /Highlighted REF-204/i }),
    ).toBeInTheDocument();
  });

  it("renders hyperlinked text across all 5 Radar tabs including Held & Snoozed", () => {
    render(<SamplesGallery initialTheme="graphite-quiet" />);

    // Workstreams tab + filter pills
    const board = screen.getByRole("region", {
      name: "Sample workstreams board",
    });
    expect(within(board).getByRole("link", { name: "PAY-412" })).toHaveAttribute(
      "href",
      "https://acme.atlassian.net/browse/PAY-412",
    );
    expect(within(board).getByRole("link", { name: "PR #318" })).toBeInTheDocument();

    fireEvent.click(within(board).getByRole("button", { name: /^Stale/i }));
    expect(
      within(board).getByRole("link", {
        name: /Legacy Settlement Batch Reconciliation/i,
      }),
    ).toBeInTheDocument();
    expect(
      within(board).queryByRole("link", {
        name: /Kafka Retry Policy & WireMock Fix/i,
      }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(board).getByRole("button", { name: /^All/i }));

    const nav = screen.getByRole("navigation", { name: "Sample Radar views" });

    // Knowledge Inbox tab
    fireEvent.click(within(nav).getByRole("button", { name: /Knowledge Inbox/i }));
    const inbox = screen.getByRole("region", { name: "Sample knowledge inbox" });
    expect(
      within(inbox).getByRole("link", {
        name: /Confirm Kafka prod TTL for @Olga/i,
      }),
    ).toBeInTheDocument();
    expect(within(inbox).getByText("Suggested reply")).toBeInTheDocument();

    // Held & Snoozed tab (surfaces held PR review #412!)
    fireEvent.click(within(nav).getByRole("button", { name: /Held & Snoozed/i }));
    const held = screen.getByRole("region", {
      name: "Sample held and snoozed queue",
    });
    expect(
      within(held).getByRole("link", {
        name: /Review PR #412/i,
      }),
    ).toHaveAttribute("href", "https://github.com/acme/ledger-api/pull/412");

    // Muted Noise tab
    fireEvent.click(within(nav).getByRole("button", { name: /Muted Noise/i }));
    const muted = screen.getByRole("region", {
      name: "Sample muted noise audit",
    });
    expect(
      within(muted).getByRole("link", {
        name: /Check Spring Boot actuator health probe timeout/i,
      }),
    ).toBeInTheDocument();

    // Shadow Ledger tab
    fireEvent.click(within(nav).getByRole("button", { name: /Shadow Ledger/i }));
    const ledger = screen.getByRole("region", {
      name: "Sample shadow work ledger",
    });
    expect(
      within(ledger).getByRole("link", {
        name: /Reviewed PR #309/i,
      }),
    ).toHaveAttribute("href", "https://github.com/acme/webhook-dispatcher/pull/309");
  });

  it("supports resolving an item from the sidebar Up Next queue into Shadow Ledger", async () => {
    render(<SamplesGallery initialTheme="graphite-quiet" />);

    const sidebar = screen.getByRole("complementary", {
      name: "Sample Focus Cockpit sidebar",
    });
    const resolveBtn = within(sidebar).getByRole("button", {
      name: "Mark Triage Sentry spike: refund-service (+148 events in 10m) done",
    });
    fireEvent.click(resolveBtn);

    await waitFor(() => {
      expect(
        within(sidebar).queryByRole("link", {
          name: /Triage Sentry spike: refund-service/i,
        }),
      ).not.toBeInTheDocument();
    });

    const nav = screen.getByRole("navigation", { name: "Sample Radar views" });
    fireEvent.click(within(nav).getByRole("button", { name: /Shadow Ledger/i }));
    const ledger = screen.getByRole("region", {
      name: "Sample shadow work ledger",
    });
    expect(
      within(ledger).getByRole("link", {
        name: /Triage Sentry spike: refund-service/i,
      }),
    ).toBeInTheDocument();
  });
});
