const {prefix, copy, done, empty} = document.body.dataset
const root = document.documentElement
const mode = localStorage.getItem("guide-theme")
root.dataset.theme = mode || (matchMedia("(prefers-color-scheme:light)").matches ? "light" : "dark")
document.getElementById("theme").onclick = () => {
  root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light"
  localStorage.setItem("guide-theme", root.dataset.theme)
}

for (const block of document.querySelectorAll("pre")) {
  if (!navigator.clipboard) continue
  const button = document.createElement("button")
  button.textContent = copy
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(block.querySelector("code").textContent)
      button.textContent = done
      setTimeout(() => {button.textContent = copy}, 1500)
    } catch {
      window.getSelection().selectAllChildren(block.querySelector("code"))
    }
  }
  block.prepend(button)
}

const box = document.querySelector("input")
const matches = document.getElementById("matches")
let articles
box.addEventListener("input", async () => {
  if (box.value.trim()) {
    articles ??= fetch(prefix + "search.json").then(response => response.json())
    const index = await articles
    const terms = box.value.toLowerCase().trim().split(/\s+/)
    matches.replaceChildren()
    for (const entry of index) {
      if (!terms.every(term => entry.source.toLowerCase().includes(term))) continue
      const link = document.createElement("a")
      link.href = prefix + entry.path
      link.textContent = entry.title
      matches.append(link)
    }
    if (!matches.childElementCount) matches.textContent = empty
  }
  if (!box.value.trim()) matches.replaceChildren()
})
