const logsPanel = document.getElementById("logsPanel")
const logsMessage = document.getElementById("logsMessage")
const logsFilters = document.getElementById("logsFilters")
const logsBody = document.getElementById("logsBody")
const logsCount = document.getElementById("logsCount")

const actionNames = {
    login: "Вход",
    logout: "Выход",
    register: "Регистрация",
    update_profile: "Изменение профиля",
    change_password: "Смена пароля",
    change_user_access: "Изменение доступа",
    create_book: "Добавление книги",
    update_book: "Редактирование книги",
    archive_book: "Архивирование книги",
    reserve_book: "Резервирование",
    issue_book: "Выдача книги",
    return_book: "Возврат книги",
    cancel_reservation: "Отмена резервирования",
}

const entityNames = {
    user: "Пользователь",
    book: "Книга",
    reservation: "Резервирование",
    loan: "Выдача",
}

let filterTimer
let logsController

async function init() {
    try {
        const response = await fetch("/api/auth/me")

        if (!response.ok) {
            throw new Error("Необходимо войти в аккаунт")
        }

        const user = await response.json()

        if (!["librarian", "admin"].includes(user.role)) {
            throw new Error("Недостаточно прав")
        }

        logsPanel.hidden = false

        await loadLogs()
    } catch (error) {
        logsMessage.textContent = error.message
    }
}

function getFilters() {
    const params = new URLSearchParams()

    const filters = {
        action: "actionFilter",
        result: "resultFilter",
        user_id: "userFilter",
        start_date: "startDate",
        end_date: "endDate",
    }

    for (const [parameter, id] of Object.entries(filters)) {
        const value = document.getElementById(id).value

        if (value) {
            params.set(parameter, value)
        }
    }

    return params
}

async function loadLogs() {
    clearTimeout(filterTimer)

    if (logsController) {
        logsController.abort()
    }

    logsController = new AbortController()

    const controller = logsController
    
    logsBody.replaceChildren()
    logsCount.textContent = ""
    logsMessage.textContent = "Загрузка журнала..."

    try {
        const params = getFilters()
        const response = await fetch(`/api/logs?${params}`, {
            signal: controller.signal,
        })

        const data = await response.json()

        if (controller.signal.aborted) {
            return
        }

        if (!response.ok) {
            throw new Error(
                typeof data.detail === "string"
                    ? data.detail
                    : "Ошибка загрузки журнала",
            )
        }

        logsCount.textContent = `Найдено записей: ${data.length}`

        logsMessage.textContent = data.length === 0 ? "Действия не найдены" : ""

        for (const log of data) {
            renderLog(log)
        }
    } catch (error) {
        if (controller.signal.aborted) {
            return
        }

        logsMessage.textContent = error.message
    }
}

function renderLog(log) {
    const row = document.createElement("tr")

    const date = new Date(log.created_at).toLocaleString("ru-RU", {
        timeZone: "Europe/Moscow",
    })

    const values = [
        date,
        log.user_name ? `${log.user_name} (#${log.user_id})` : "Неизвестен",

        actionNames[log.action] || log.action,

        `${entityNames[log.entity_type] || log.entity_type} ${
            log.entity_id === null ? "" : "#" + log.entity_id
        }`,
    ]

    for (const value of values) {
        const cell = document.createElement("td")
        cell.textContent = value
        row.append(cell)
    }

    const result = document.createElement("td")

    result.textContent = log.result === "success" ? "Успешно" : "Ошибка"

    result.className =
        log.result === "success" ? "logs__success" : "logs__failure"

    const details = document.createElement("td")

    if (log.details) {
        details.textContent = log.details
    }

    if (log.old_values || log.new_values) {
        const disclosure = document.createElement("details")
        const summary = document.createElement("summary")
        const content = document.createElement("pre")

        summary.textContent = "Посмотреть изменения"

        content.textContent = JSON.stringify(
            {
                До: log.old_values,
                После: log.new_values,
            },
            null,
            2,
        )

        disclosure.append(summary, content)
        details.append(disclosure)
    }

    row.append(result, details)
    logsBody.append(row)
}

logsFilters.addEventListener("submit", (event) => {
    event.preventDefault()
})

logsFilters.addEventListener("change", (event) => {
    if (event.target.id !== "userFilter") {
        loadLogs()
    }
})

document.getElementById("userFilter").addEventListener("input", () => {
    clearTimeout(filterTimer)

    if (logsController) {
        logsController.abort()
    }

    filterTimer = setTimeout(() => {
        if (logsFilters.reportValidity()) {
            loadLogs()
        }
    }, 300)
})

logsFilters.addEventListener("reset", () => {
    setTimeout(loadLogs, 0)
})

init()
