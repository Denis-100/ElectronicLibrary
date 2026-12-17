async function downloadCsv(url, message) {
    try {
        message.textContent = "Формирование файла..."

        const response = await fetch(url)

        if (!response.ok) {
            const data = await response.json()

            throw new Error(
                typeof data.detail === "string"
                    ? data.detail
                    : "Ошибка экспорта",
            )
        }

        const disposition = response.headers.get("Content-Disposition")

        const filename =
            disposition?.match(/filename="([^"]+)"/)?.[1] ?? "report.csv"

        const blob = await response.blob()
        const fileUrl = URL.createObjectURL(blob)

        const link = document.createElement("a")
        link.href = fileUrl
        link.download = filename

        document.body.append(link)
        link.click()
        link.remove()

        setTimeout(() => URL.revokeObjectURL(fileUrl), 1000)

        message.textContent = "Файл сформирован и передан на скачивание"
    } catch (error) {
        message.textContent = error.message
    }
}
