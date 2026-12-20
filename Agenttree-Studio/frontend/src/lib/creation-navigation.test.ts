import { expect, it } from "vitest"
import { creationBack, creationParams, creationUrl, originOfPage, readCreationOrigin } from "./creation-navigation"

it.each([
  "", "from=https%3A%2F%2Fexample.test", "from=%2F%2Fexample.test", "from=%2Ftrees%2Fnew%2Farchitect",
  "from=prototype", "from=constructor", "from=home&from=teams", "from=team",
])("uses Teams for a rejected or missing origin (%s)", query => {
  expect(creationBack(readCreationOrigin(new URLSearchParams(query))).path).toBe("/trees")
})

it("keeps a whitelisted origin separate from workflow parameters on reload", () => {
  const from = originOfPage("/dashboard/")
  const job = creationParams(from, { job: "saved-job" })
  expect(creationUrl("/trees/new/architect", from, { job: "saved-job" })).toBe("/trees/new/architect?job=saved-job&from=dashboard")
  expect(creationBack(readCreationOrigin(job)).path).toBe("/dashboard")
})

it("resolves a contextual return only to a normal detail route", () => {
  const input = new URLSearchParams("from=team")
  expect(creationBack(readCreationOrigin(input, "existing-tree"), "existing-tree").path).toBe("/trees/existing-tree")
  for (const invalid of ["new", "NEW", "../new", "a/b"]) {
    expect(creationBack(readCreationOrigin(input, invalid), invalid).path).toBe("/trees")
  }
})
