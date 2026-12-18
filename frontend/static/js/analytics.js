const periodForm = document.getElementById("periodForm")
const startDate = document.getElementById("startDate")
const endDate = document.getElementById("endDate")
const analyticsPanel = document.getElementById("analyticsPanel")
const message = document.getElementById("analyticsMessage")
const metrics = document.getElementById("metrics")
const popularBooks = document.getElementById("popularBooks")
const genreStatistics = document.getElementById("genreStatistics")

const metricNames = {
    reservations_count: "Резервирования",
    loans_count: "Выдано книг",
    returns_count: "Возвращено книг",
    active_readers_count: "Активные читатели",
    overdue_returns_count: "Возвраты с просрочкой",
}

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

        const label = document.createElement("span")
        label.textContent = name

        const value = document.createElement("p")
        value.className = "analytics__value"
        value.textContent = data[key]

        card.append(label, value)
        metrics.append(card)
    }
}

function renderPopularBooks(books) {
    popularBooks.replaceChildren()

    if (!books.length) {
        popularBooks.textContent = "За период нет выдач"
        return
    }

    const max = Math.max(...books.map((book) => book.count))

    for (const book of books) {
        const row = document.createElement("div")
        row.className = "chart__row"

        const label = document.createElement("p")
        label.textContent = `${book.title} (№${book.id}) — ${book.count}`

        const track = document.createElement("div")
        track.className = "chart__track"

        const bar = document.createElement("div")
        bar.className = "chart__bar"
        bar.style.width = `${(book.count / max) * 100}%`

        track.append(bar)
        row.append(label, track)
        popularBooks.append(row)
    }
}

function renderGenres(genres) {
    genreStatistics.replaceChildren()

    if (!genres.length) {
        genreStatistics.textContent = "За период нет выдач"
        return
    }

    const colors = [
        "#205344",
        "#779784",
        "#b88153",
        "#cbb17b",
        "#46586d",
        "#725879",
    ]

    const total = genres.reduce((sum, genre) => sum + genre.count, 0)

    const pie = document.createElement("div")
    pie.className = "chart__pie"

    const segments = []
    let position = 0

    genreStatistics.append(pie)

    genres.forEach((genre, index) => {
        const color = colors[index % colors.length]
        const percent = (genre.count / total) * 100

        segments.push(`${color} ${position}% ${position + percent}%`)

        position += percent

        const item = document.createElement("div")
        item.className = "chart__legend-item"

        const marker = document.createElement("span")
        marker.className = "chart__color"
        marker.style.backgroundColor = color

        const label = document.createElement("span")
        label.textContent = `${genre.name}: ${genre.count} (${percent.toFixed(1)}%)`

        item.append(marker, label)
        genreStatistics.append(item)
    })

    pie.style.background = `conic-gradient(${segments.join(",")})`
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
