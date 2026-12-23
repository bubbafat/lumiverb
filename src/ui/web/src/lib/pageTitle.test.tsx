import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { photoTitle, usePageTitle, usePhotoTitle } from "./pageTitle";

function Page({ names }: { names: (string | null | undefined)[] }) {
  usePageTitle(...names);
  return null;
}

function Photo({ label }: { label: string }) {
  usePhotoTitle(label);
  return null;
}

beforeEach(() => {
  // West of UTC, where a photo taken early on the 12th by its camera's clock is the 11th in local time.
  vi.stubEnv("TZ", "America/Los_Angeles");
  document.title = "Lumiverb";
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
});

describe("photoTitle", () => {
  it("is the day it was taken, by the camera's clock", () => {
    expect(new Date("2024-06-12T01:30:00Z").getDate()).toBe(11);  // the test's clock really is west of UTC
    const title = photoTitle("2024-06-12T01:30:00Z", "image/jpeg");
    expect(title).toMatch(/\b12\b/);
    expect(title).toContain("2024");
    expect(title).not.toMatch(/\b11\b/);
    expect(title).not.toMatch(/\d:\d/);
  });

  it("says what it is without a date", () => {
    expect(photoTitle(null, "image/jpeg")).toBe("Photo");
    expect(photoTitle(undefined, "video/mp4")).toBe("Video");
    expect(photoTitle("", "video")).toBe("Video");
    expect(photoTitle("not a date", "image/heic")).toBe("Photo");
  });
});

describe("usePageTitle", () => {
  it("names the page, most specific first", () => {
    render(<Page names={["Library settings", "Holidays"]} />);
    expect(document.title).toBe("Library settings · Holidays · Lumiverb");
  });

  it("leaves out a name not loaded yet, then adds it", () => {
    const { rerender } = render(<Page names={[undefined]} />);
    expect(document.title).toBe("Lumiverb");
    rerender(<Page names={["Holidays"]} />);
    expect(document.title).toBe("Holidays · Lumiverb");
  });

  it("puts an open photo first, and takes it away when it closes", () => {
    const { rerender } = render(
      <>
        <Page names={["Holidays"]} />
        <Photo label="Jun 12, 2024" />
      </>,
    );
    expect(document.title).toBe("Jun 12, 2024 · Holidays · Lumiverb");
    rerender(<Page names={["Holidays"]} />);
    expect(document.title).toBe("Holidays · Lumiverb");
  });

  it("keeps the newer page's title when an older one goes after it", () => {
    const { rerender } = render(
      <>
        <Page key="a" names={["Archive"]} />
        <Page key="b" names={["Trash"]} />
      </>,
    );
    expect(document.title).toBe("Trash · Lumiverb");
    rerender(<Page key="b" names={["Trash"]} />);
    expect(document.title).toBe("Trash · Lumiverb");
  });

  it("keeps a photo open in a newer viewer when an older one with the same date closes", () => {
    const { rerender } = render(
      <>
        <Photo key="a" label="Photo" />
        <Photo key="b" label="Photo" />
      </>,
    );
    rerender(<Photo key="b" label="Photo" />);
    expect(document.title).toBe("Photo · Lumiverb");
  });

  it("follows the page that's shown, and goes back to Lumiverb with none", () => {
    const { rerender, unmount } = render(<Page key="a" names={["Archive"]} />);
    rerender(<Page key="b" names={["Trash"]} />);
    expect(document.title).toBe("Trash · Lumiverb");
    unmount();
    expect(document.title).toBe("Lumiverb");
  });
});
