import { render, screen } from "@testing-library/react"
import { expect, it } from "vitest"
import { ChatMarkdown } from "./chat-markdown"

it("renders GFM tables and fenced code without loading model-supplied images or raw HTML", () => {
  const text = [
    "| Item | Result |", "| --- | --- |", "| Sample | Passed |", "",
    "```txt", "sample output", "```", "",
    "![Evidence image](https://example.com/pixel.png)", "",
    "<iframe src=\"https://example.com\"></iframe>", "",
    "[Unsafe link](javascript:alert%281%29)",
  ].join("\n")
  const { container } = render(<ChatMarkdown text={text} />)
  expect(screen.getByRole("table")).toHaveTextContent("Sample")
  expect(container.querySelector("pre code")).toHaveTextContent("sample output")
  expect(screen.getByText("Evidence image")).toBeVisible()
  expect(container.querySelector("img,iframe")).toBeNull()
  expect(screen.getByText("Unsafe link")).not.toHaveAttribute("href", expect.stringMatching(/^javascript:/i))
})
