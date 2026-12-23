const logsPanel = document.getElementById("logsPanel")
const logsMessage = document.getElementById("logsMessage")
const logsFilters = document.getElementById("logsFilters")
const logsBody = document.getElementById("logsBody")
const logsCount = document.getElementById("logsCount")

const actionNames = {
    restore_book: "Восстановление книги",
    archive_copy: "Списание экземпляра",
    restore_copy: "Восстановление экземпляра",
    replace_reservation: "Замена экземпляра",
    renew: "Продление выдачи",
    manage_genre: "Изменение жанров",
    add_favorite: "Добавление в избранное",
    remove_favorite: "Удаление из избранного",
    review: "Оценка книги",
    remove_review: "Удаление оценки",
    upload_pdf: "Загрузка PDF",
    delete_pdf: "Удаление PDF",
    upload_cover: "Загрузка обложки",
    delete_cover: "Удаление обложки",
    description: "Изменение описания",

    login: "Вход",
    logout: "Выход",
    register: "Регистрация",
    update_profile: "Изменение профиля",
    change_password: "Смена пароля",
    change_user_access: "Изменение доступа",
    initialize_admin: "Первичная настройка администратора",
    create_copies: "Добавление экземпляров",
    auto_cancel_reservation: "Автоматическая отмена резервирования",
    create_book: "Добавление книги",
    import_books: "Импорт книг",
    bulk_archive_book: "Массовое архивирование книг",
    bulk_change_book_genre: "Массовое изменение жанра",
    update_book: "Редактирование книги",
    archive_book: "Архивирование книги",
    reserve_book: "Резервирование",
    issue_book: "Выдача книги",
    return_book: "Возврат книги",
    cancel_reservation: "Отмена резервирования",
}

const entityNames = {
    genre: "Жанр",
    user: "Пользователь",
    book: "Книга",
    book_copy: "Экземпляр книги",
    reservation: "Резервирование",
    loan: "Выдача",
}

let filterTimer
let logsController

const filters = {
    action: "actionFilter",
    result: "resultFilter",
    user_id: "userFilter",
    subject_user_id: "subjectUserFilter",
    start_date: "startDate",
    end_date: "endDate",
}
const actorInput = document.getElementById(filters.user_id)
const subjectInput = document.getElementById(filters.subject_user_id)
const initialFilters = new URLSearchParams(location.search)

async function init() {
    const user = await Library.ready
    if (!["librarian", "admin"].includes(user?.role)) {
        Library.deny(logsMessage, user)
        return
    }
    const isAdmin = user.role === "admin"
    if (!isAdmin && initialFilters.has("subject_user_id")) {
        Library.notice(logsMessage, "Журнал действий с конкретным аккаунтом доступен только администратору.", true)
        return
    }
    document.getElementById("subjectUserFilterField").hidden = !isAdmin
    subjectInput.disabled = !isAdmin
    for (const [parameter, id] of Object.entries(filters)) {
        const field = document.getElementById(id)
        if (!field.disabled && initialFilters.has(parameter)) {
            field.value = initialFilters.get(parameter)
            if (!field.checkValidity()) field.value = ""
        }
    }
    logsPanel.hidden = false
    await loadLogs()
}

function getFilters() {
    const params = new URLSearchParams()
    for (const [parameter, id] of Object.entries(filters)) {
        const field = document.getElementById(id)
        if (!field.disabled && field.value) params.set(parameter, field.value)
    }
    return params
}

function reflectFilters(params) {
    const url = new URL(location.href)
    for (const name of Object.keys(filters)) {
        if (params.has(name)) url.searchParams.set(name, params.get(name))
        else url.searchParams.delete(name)
    }
    if (url.href !== location.href) history.replaceState(history.state, "", url)
    const scope = document.getElementById("logUserScope")
    const parts = []
    if (params.has("user_id")) parts.push(`Автор действий: №${params.get("user_id")}`)
    if (params.has("subject_user_id")) parts.push(`Действия с аккаунтом: №${params.get("subject_user_id")}`)
    scope.textContent = parts.join(". ")
    scope.hidden = parts.length === 0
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
    Library.notice(logsMessage, "Загрузка журнала…")

    try {
        const params = getFilters()
        reflectFilters(params)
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

        Library.notice(logsMessage, data.length === 0 ? "Действия не найдены" : "")

        for (const log of data) {
            renderLog(log)
        }
    } catch (error) {
        if (controller.signal.aborted) {
            return
        }

        Library.notice(logsMessage, error.message, true)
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
        summary.textContent = "Посмотреть изменения"
        const content = changeGrid(log.old_values || {}, log.new_values || {})
        if(content)disclosure.append(summary, content)
        if(content)details.append(disclosure)

    }

    row.append(result, details)
    logsBody.append(row)
}

logsFilters.addEventListener("submit", (event) => {
    event.preventDefault()
    if (logsFilters.reportValidity()) loadLogs()
})

logsFilters.addEventListener("change", (event) => {
    if (event.target !== actorInput && event.target !== subjectInput && logsFilters.reportValidity()) loadLogs()
})

for (const field of [actorInput, subjectInput]) field.addEventListener("input", () => {
    clearTimeout(filterTimer)
    logsController?.abort()
    filterTimer = setTimeout(() => {
        if (logsFilters.reportValidity()) loadLogs()
    }, 300)
})

logsFilters.addEventListener("reset", () => {
    setTimeout(loadLogs, 0)
})

init()

function changeGrid(before,after){
    const labels={
        id:"Номер записи",title:"Название",author:"Автор",genre_id:"Номер жанра",
        publication_year:"Год издания",description:"Описание",cover_path:"Обложка",pdf_path:"Книга PDF",
        is_active:"Активность",archived_at:"Дата архива",favorite:"В избранном",name:"Название",
        full_name:"ФИО",email:"Электронная почта",role:"Роль",status:"Статус",
        user_id:"Номер читателя",book_id:"Номер книги",copy_id:"Номер экземпляра",
        issued_copy:"Выданный экземпляр",issued_by:"Номер сотрудника",issued_at:"Дата выдачи",
        due_date:"Вернуть до",returned_at:"Дата возврата",created_at:"Создано",expires_at:"Срок резерва",
        renewed:"Продлено",count:"Количество",copy_ids:"Номера экземпляров",
        imported_count:"Импортировано",rejected_count:"Отклонено"
    }
    function format(key,value){
        if(value==null||value==="")return "Не указано"
        if(typeof value==="boolean")return value?"Да":"Нет"
        if(Array.isArray(value))return value.join(", ")
        if(key==="role")return Library.roleNames[value]||value
        if(key==="status")return ({active:"Действует",cancelled:"Отменён",expired:"Истёк",completed:"Завершён"})[value]||value
        if(key==="due_date")return value.split("-").reverse().join(".")
        if(key.endsWith("_at"))return new Date(value).toLocaleString("ru-RU",{timeZone:"Europe/Moscow"})
        return String(value)
    }
    const grid=Library.node("div",undefined,"change-grid")
    for(const key of new Set([...Object.keys(before),...Object.keys(after)])){
        const old=before[key],next=after[key]
        if(JSON.stringify(old??null)===JSON.stringify(next??null))continue
        const line=Library.node("div",undefined,"change-line")
        line.append(Library.node("strong",labels[key]||key.replaceAll("_"," ")))
        for(const [caption,value] of [["Было",old],["Стало",next]]){
            const cell=Library.node("span")
            cell.append(Library.node("small",caption),value===undefined?"—":format(key,value))
            line.append(cell)
        }
        grid.append(line)
    }
    return grid.childElementCount?grid:null
}
