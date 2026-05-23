from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QLabel,
    QSplitter,
    QApplication,
)

class UsedScriptsDialog(QDialog):
    def __init__(self, scripts, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Executed Scripts History")
        self.resize(800, 600)
        
        self.scripts = scripts
        
        layout = QVBoxLayout(self)
        
        # Splitter for list and code view
        splitter = QSplitter(Qt.Horizontal)
        
        # List of scripts
        self.list_widget = QListWidget()
        for i, s in enumerate(self.scripts):
            item = QListWidgetItem(f"{s['timestamp']} - {s['description']}")
            item.setData(Qt.UserRole, i)
            self.list_widget.addItem(item)
            
        self.list_widget.currentRowChanged.connect(self._on_selection_changed)
        
        # Code view
        right_widget = QVBoxLayout()
        self.code_view = QPlainTextEdit()
        self.code_view.setReadOnly(True)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.code_view.setFont(mono)
        
        self.copy_btn = QPushButton("Copy to Clipboard")
        self.copy_btn.clicked.connect(self._on_copy)
        self.copy_btn.setEnabled(False)
        
        right_container = QVBoxLayout()
        right_container.addWidget(QLabel("Script Code:"))
        right_container.addWidget(self.code_view)
        right_container.addWidget(self.copy_btn)
        
        right_widget_container = QWidget()
        right_widget_container.setLayout(right_container)
        
        splitter.addWidget(self.list_widget)
        splitter.addWidget(right_widget_container)
        splitter.setStretchFactor(1, 2)
        
        layout.addWidget(splitter)
        
        # Bottom buttons
        btn_layout = QHBoxLayout()
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btn_layout.addStretch()
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)
        
        if self.scripts:
            self.list_widget.setCurrentRow(len(self.scripts) - 1)

    def _on_selection_changed(self, row):
        if row >= 0:
            script = self.scripts[row]
            self.code_view.setPlainText(script["code"])
            self.copy_btn.setEnabled(True)
        else:
            self.code_view.clear()
            self.copy_btn.setEnabled(False)

    def _on_copy(self):
        QApplication.clipboard().setText(self.code_view.toPlainText())
        self.copy_btn.setText("Copied!")
        from qgis.PyQt.QtCore import QTimer
        QTimer.singleShot(2000, lambda: self.copy_btn.setText("Copy to Clipboard"))

from qgis.PyQt.QtWidgets import QWidget
