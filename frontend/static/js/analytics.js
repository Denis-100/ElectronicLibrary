const periodForm = document.getElementById("periodForm")
const startDate = document.getElementById("startDate")
const endDate = document.getElementById("endDate")
const analyticsPanel = document.getElementById("analyticsPanel")
const message = document.getElementById("analyticsMessage")
const metrics = document.getElementById("metrics")
const popularBooks = document.getElementById("popularBooks")
const genreStatistics = document.getElementById("genreStatistics")

const metricNames = {
    loans_count: "Выдано книг",
    returns_count: "Возвращено книг",
    reservations_count: "Резервирования",
    active_readers_count: "Активные читатели",
    overdue_returns_count: "Возвраты с просрочкой",
}
const whole = new Intl.NumberFormat("ru-RU")
const share = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 })

let controller = null
let refreshTimer = null

async function loadStatistics() {
    controller?.abort()

    if (!periodForm.checkValidity() || startDate.value > endDate.value) {
        analyticsPanel.hidden = true
        message.textContent = "Укажите корректный период"
        return
    }

    const request = new AbortController()
    controller = request

    try {
        const params = new URLSearchParams({
            start_date: startDate.value,
            end_date: endDate.value,
        })

        const response = await fetch(`/api/analytics?${params}`, {
            signal: request.signal,
        })

        const data = await response.json()

        if (!response.ok) {
            if ([401, 403].includes(response.status)) {
                clearInterval(refreshTimer)
                periodForm.hidden = true
            }
            throw new Error(
                typeof data.detail === "string"
                    ? data.detail
                    : "Ошибка загрузки статистики",
            )
        }

        if (request.signal.aborted) {
            return
        }

        renderMetrics(data)
        renderPopularBooks(data.popular_books)
        renderGenres(data.genre_statistics)

        analyticsPanel.hidden = false
        message.textContent = "Статистика актуальна"
    } catch (error) {
        if (request.signal.aborted) {
            return
        }

        analyticsPanel.hidden = true
        message.textContent = error.message
    }
}

function renderMetrics(data) {
    metrics.replaceChildren()

    for (const [key, name] of Object.entries(metricNames)) {
        const card = document.createElement("article")
        card.className = "analytics__metric"
        if (key === "loans_count" || key === "returns_count") card.classList.add("analytics__metric--primary")
        card.dataset.metric = key

        const label = document.createElement("span")
        label.textContent = name

        const value = document.createElement("p")
        value.className = "analytics__value"
        value.textContent = whole.format(data[key])

        card.append(label, value)
        metrics.append(card)
    }
}

function noIssues(container) {
    const note = document.createElement("p")
    note.className = "chart-empty"
    note.textContent = "За период нет выдач"
    container.replaceChildren(note)
}

function renderPopularBooks(books) {
    popularBooks.replaceChildren()
    if (!books.length) return noIssues(popularBooks)

    const max = Math.max(1, ...books.map((book) => book.count))
    books.forEach((book, index) => {
        const row = document.createElement("div")
        row.className = "chart__row"
        const rank = document.createElement("span")
        rank.className = "chart-rank"
        rank.setAttribute("aria-hidden", "true")
        rank.textContent = String(index + 1).padStart(2, "0")
        const data = document.createElement("div")
        data.className = "chart-rank-data"
        const label = document.createElement("p")
        label.className = "chart-rank-label"
        const name = document.createElement("span")
        name.textContent = `${book.title} (№${book.id})`
        const count = document.createElement("strong")
        count.className = "chart-rank-count"
        count.textContent = whole.format(book.count)
        label.append(name, count)

        const track = document.createElement("div")
        track.className = "chart__track"
        track.setAttribute("aria-hidden", "true")
        const bar = document.createElement("div")
        bar.className = "chart__bar"
        bar.style.width = `${(book.count / max) * 100}%`
        track.append(bar)
        data.append(label, track)
        row.append(rank, data)
        popularBooks.append(row)
    })
}

function renderGenres(genres) {
    genreStatistics.replaceChildren()
    const total = genres.reduce((sum, genre) => sum + genre.count, 0)
    if (!total) return noIssues(genreStatistics)

    const colors = ["#205344", "#779784", "#b88153", "#cbb17b", "#46586d", "#725879"]
    const layout = document.createElement("div")
    layout.className = "chart-genre-layout"
    const pie = document.createElement("div")
    pie.className = "chart__pie"
    pie.setAttribute("aria-hidden", "true")
    const pieCenter = document.createElement("span")
    pieCenter.className = "chart-pie-center"
    const pieTotal = document.createElement("strong")
    pieTotal.textContent = whole.format(total)
    pieCenter.append(pieTotal, "всего")
    pie.append(pieCenter)
    const legend = document.createElement("ul")
    legend.className = "chart-legend"
    legend.setAttribute("aria-label", "Число выдач и доля каждого жанра")

    const segments = []
    let position = 0
    genres.forEach((genre, index) => {
        const color = colors[index % colors.length]
        const percent = (genre.count / total) * 100
        const end = index === genres.length - 1 ? 100 : position + percent
        segments.push(`${color} ${position}% ${end}%`)
        position = end

        const item = document.createElement("li")
        item.className = "chart__legend-item"
        const name = document.createElement("span")
        name.className = "chart-legend-name"
        const marker = document.createElement("span")
        marker.className = "chart__color"
        marker.setAttribute("aria-hidden", "true")
        marker.style.backgroundColor = color
        name.append(marker, genre.name)
        const value = document.createElement("strong")
        value.className = "chart-legend-values"
        value.textContent = `${whole.format(genre.count)} · ${share.format(percent)}%`
        item.append(name, value)
        legend.append(item)
    })
    pie.style.background = `conic-gradient(${segments.join(",")})`
    layout.append(pie, legend)
    genreStatistics.append(layout)
}

const today = new Date(Date.now() + 3 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10)

startDate.value = today.slice(0, 7) + "-01"
endDate.value = today

periodForm.addEventListener("submit", (event) => {
    event.preventDefault()
    loadStatistics()
})

startDate.addEventListener("change", loadStatistics)
endDate.addEventListener("change", loadStatistics)

Library.ready.then(user => {
    if (!["librarian", "admin"].includes(user?.role)) {
        Library.deny(message, user)
        return
    }
    periodForm.hidden = false
    loadStatistics()
    refreshTimer = setInterval(() => { if (!document.hidden) loadStatistics() }, 15000)
})

document.getElementById("exportAnalytics").addEventListener("click", () => {
    const exportMessage = document.getElementById("exportMessage")

    if (!periodForm.reportValidity() || startDate.value > endDate.value) {
        exportMessage.textContent = "Некорректный период"
        return
    }

    const params = new URLSearchParams({
        start_date: startDate.value,
        end_date: endDate.value,
    })

    downloadCsv(`/api/analytics/export?${params}`, exportMessage)
})
