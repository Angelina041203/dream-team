const form = document.getElementById("upload-form");
const submitBtn = document.getElementById("submit-btn");
const errorEl = document.getElementById("error");
const resultsEl = document.getElementById("results");

function setupDropzone(dropzoneId, inputId, filenameId) {
    const dropzone = document.getElementById(dropzoneId);
    const input = document.getElementById(inputId);
    const filenameEl = document.getElementById(filenameId);

    const updateLabel = () => {
        if (input.files.length > 0) {
            filenameEl.textContent = input.files[0].name;
            dropzone.classList.add("has-file");
        } else {
            filenameEl.textContent = "Выберите или перетащите файл .docx";
            dropzone.classList.remove("has-file");
        }
    };

    input.addEventListener("change", updateLabel);

    dropzone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropzone.classList.add("dragover");
    });

    dropzone.addEventListener("dragleave", () => {
        dropzone.classList.remove("dragover");
    });

    dropzone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.classList.remove("dragover");
        if (e.dataTransfer.files.length > 0) {
            input.files = e.dataTransfer.files;
            updateLabel();
        }
    });
}

setupDropzone("dropzone1", "file1", "filename1");
setupDropzone("dropzone2", "file2", "filename2");

function renderDiff(container, diffHtml) {
    container.innerHTML = diffHtml.trim() !== ""
        ? diffHtml
        : "<p><em>Документ не содержит текста</em></p>";
}

form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errorEl.classList.add("hidden");
    resultsEl.classList.add("hidden");

    const file1 = document.getElementById("file1").files[0];
    const file2 = document.getElementById("file2").files[0];

    if (!file1 || !file2) {
        errorEl.textContent = "Пожалуйста, выберите оба файла.";
        errorEl.classList.remove("hidden");
        return;
    }

    const formData = new FormData();
    formData.append("file1", file1);
    formData.append("file2", file2);

    submitBtn.disabled = true;
    submitBtn.textContent = "Загрузка...";

    try {
        const response = await fetch("/api/upload", {
            method: "POST",
            body: formData,
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || "Ошибка загрузки файлов");
        }

        document.getElementById("result-title1").textContent = data.old.name;
        document.getElementById("result-title2").textContent = data.new.name;
        renderDiff(document.getElementById("result-text1"), data.old.html);
        renderDiff(document.getElementById("result-text2"), data.new.html);

        resultsEl.classList.remove("hidden");
    } catch (err) {
        errorEl.textContent = err.message;
        errorEl.classList.remove("hidden");
    } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = "Загрузить";
    }
});
