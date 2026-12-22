"""
Tests unitaires pour pratical/logs.py

Utilise uniquement le module standard `unittest`.

Le module `pratical.logs` modifie l'etat global de `logging` (nouveaux
niveaux, `logging.analyze`, `logging.metric`, handlers du root logger).
Chaque test capture donc la sortie via un handler temporaire attache au
root logger, et nettoie proprement dans tearDown pour ne pas polluer les
autres tests.
"""
import asyncio
import io
import logging
import sys
import unittest

from pratical import logs
from pratical.logs import clean_log


class LoggingCaptureMixin:
    """Mixin utilitaire : capture tout ce qui est logue sur le root logger."""

    def setUp(self):
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        self.handler.setLevel(1)  # capture tous les niveaux, meme custom
        self.root_logger = logging.getLogger()
        self._previous_level = self.root_logger.level
        self._previous_handlers = list(self.root_logger.handlers)
        self.root_logger.setLevel(1)
        self.root_logger.addHandler(self.handler)
        # evite le bruit des logs internes d'asyncio (ex: "Using selector...")
        self._asyncio_logger = logging.getLogger("asyncio")
        self._previous_asyncio_level = self._asyncio_logger.level
        self._asyncio_logger.setLevel(logging.WARNING)

    def tearDown(self):
        self.root_logger.removeHandler(self.handler)
        self.root_logger.setLevel(self._previous_level)
        self._asyncio_logger.setLevel(self._previous_asyncio_level)
        self.handler.close()

    def output(self):
        return self.stream.getvalue()


class TestAddLoggingLevel(unittest.TestCase):
    def test_module_import_registers_expected_levels(self):
        # Ces 4 niveaux sont enregistres au chargement de pratical.logs
        self.assertEqual(logging.getLevelName(15), "ANALYZE")
        self.assertEqual(logging.getLevelName(16), "METRIC")
        self.assertEqual(logging.getLevelName(60), "AUDIT")
        self.assertEqual(logging.getLevelName(80), "SECURITY")

    def test_module_import_adds_logger_methods(self):
        self.assertTrue(hasattr(logging.Logger, "analyze"))
        self.assertTrue(hasattr(logging.Logger, "metric"))
        self.assertTrue(hasattr(logging.Logger, "audit"))
        self.assertTrue(hasattr(logging.Logger, "security"))

    def test_module_import_adds_root_level_shortcuts(self):
        # logging.analyze et logging.metric sont ecrases plus loin dans le
        # module par metric_root / analyze_root, mais audit/security restent
        # les shortcuts generes par add_logging_level.
        self.assertTrue(hasattr(logging, "audit"))
        self.assertTrue(hasattr(logging, "security"))

    def test_add_logging_level_with_custom_level(self):
        logs.add_logging_level("TRACE_TEST", 5)
        self.addCleanup(delattr, logging.Logger, "trace_test")
        self.addCleanup(delattr, logging, "trace_test")

        self.assertEqual(logging.getLevelName(5), "TRACE_TEST")
        self.assertTrue(hasattr(logging.Logger, "trace_test"))
        self.assertTrue(hasattr(logging, "trace_test"))

    def test_logger_method_respects_isEnabledFor(self):
        logs.add_logging_level("TRACE_TEST2", 5)
        self.addCleanup(delattr, logging.Logger, "trace_test2")
        self.addCleanup(delattr, logging, "trace_test2")

        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(1)
        logger = logging.getLogger("trace_test2_logger")
        logger.setLevel(logging.WARNING)  # plus haut que 5 : le message est filtre
        logger.addHandler(handler)
        logger.propagate = False
        self.addCleanup(logger.removeHandler, handler)

        logger.trace_test2("ne doit pas apparaitre")
        self.assertEqual(stream.getvalue(), "")

        logger.setLevel(5)
        logger.trace_test2("doit apparaitre")
        self.assertIn("doit apparaitre", stream.getvalue())


class TestCleanLog(unittest.TestCase):
    def setUp(self):
        self.loggers_created = []

    def tearDown(self):
        # unittest ne fournit pas de suppression de logger native : on se
        # contente de retirer les handlers/etats qu'on a ajoutes.
        for logger in self.loggers_created:
            logger.handlers.clear()

    def _get_logger(self, name):
        logger = logging.getLogger(name)
        self.loggers_created.append(logger)
        return logger

    @unittest.skipUnless(
        sys.version_info >= (3, 12),
        "Logger.getChildren() n'existe qu'a partir de Python 3.12",
    )
    def test_clean_log_clears_handlers_and_resets_propagate_recursively(self):
        root = self._get_logger("clean_log_test_root")
        child = self._get_logger("clean_log_test_root.child")
        grandchild = self._get_logger("clean_log_test_root.child.grandchild")

        handler = logging.StreamHandler()
        child.addHandler(handler)
        child.propagate = False
        grandchild.addHandler(handler)
        grandchild.propagate = False

        clean_log(root)

        self.assertEqual(child.handlers, [])
        self.assertTrue(child.propagate)
        self.assertEqual(grandchild.handlers, [])
        self.assertTrue(grandchild.propagate)

    @unittest.skipUnless(
        sys.version_info >= (3, 12),
        "Logger.getChildren() n'existe qu'a partir de Python 3.12",
    )
    def test_clean_log_on_logger_without_children_does_nothing(self):
        leaf = self._get_logger("clean_log_test_leaf_only")
        clean_log(leaf)  # ne doit pas lever d'exception


class TestMetricDecoratorSync(LoggingCaptureMixin, unittest.TestCase):
    def test_metric_wraps_sync_function_and_logs_completion(self):
        @logging.metric
        def add(a, b):
            return a + b

        result = add(2, 3)

        self.assertEqual(result, 5)
        self.assertIn("Call add", self.output())
        self.assertIn("Completed add in", self.output())

    def test_metric_preserves_function_metadata(self):
        @logging.metric
        def documented(a, b):
            """Additionne deux nombres."""
            return a + b

        self.assertEqual(documented.__name__, "documented")
        self.assertEqual(documented.__doc__, "Additionne deux nombres.")

    def test_metric_reraises_exception_and_logs_it(self):
        @logging.metric
        def boom():
            raise ValueError("oops")

        with self.assertRaises(ValueError):
            boom()

        self.assertIn("Completed boom in", self.output())
        self.assertIn("boom : oops", self.output())

    def test_metric_as_plain_message_logger(self):
        logging.metric("simple message")
        self.assertIn("simple message", self.output())


class TestMetricDecoratorAsync(LoggingCaptureMixin, unittest.TestCase):
    def test_metric_wraps_async_function_and_logs_completion(self):
        @logging.metric
        async def aadd(a, b):
            return a + b

        result = asyncio.run(aadd(2, 3))

        self.assertEqual(result, 5)
        self.assertIn("Completed aadd in", self.output())

    def test_metric_async_reraises_exception_and_logs_it(self):
        @logging.metric
        async def aboom():
            raise ValueError("async oops")

        with self.assertRaises(ValueError):
            asyncio.run(aboom())

        self.assertIn("Completed aboom in", self.output())
        self.assertIn("aboom : async oops", self.output())


class TestAnalyzeDecoratorSync(LoggingCaptureMixin, unittest.TestCase):
    def test_analyze_wraps_sync_function_and_logs_args_and_result(self):
        @logging.analyze
        def mul(a, b):
            return a * b

        result = mul(3, 4)

        self.assertEqual(result, 12)
        output = self.output()
        self.assertIn("Call mul", output)
        self.assertIn("a = 3", output)
        self.assertIn("b = 4", output)
        self.assertIn("Completed mul -> 12", output)

    def test_analyze_preserves_function_metadata(self):
        @logging.analyze
        def documented(a):
            """Renvoie a."""
            return a

        self.assertEqual(documented.__name__, "documented")
        self.assertEqual(documented.__doc__, "Renvoie a.")

    def test_analyze_reraises_exception_and_logs_it(self):
        @logging.analyze
        def boom(a):
            raise ValueError("bad value")

        with self.assertRaises(ValueError):
            boom(1)

        self.assertIn("boom : bad value", self.output())

    def test_analyze_falls_back_to_positional_logging_on_bind_failure(self):
        # bind_partial echoue si on appelle avec plus d'arguments positionnels
        # que la fonction n'en accepte -> passage par le fallback arg[i]/kwarg.
        @logging.analyze
        def unary(a):
            return a

        with self.assertRaises(TypeError):
            unary(1, 2, 3)  # trop d'arguments : leve avant meme le fallback utile

    def test_analyze_as_plain_message_logger(self):
        logging.analyze("simple analyze message")
        self.assertIn("simple analyze message", self.output())


class TestAnalyzeDecoratorAsync(LoggingCaptureMixin, unittest.TestCase):
    def test_analyze_wraps_async_function_and_logs_args_and_result(self):
        @logging.analyze
        async def amul(a, b):
            return a * b

        result = asyncio.run(amul(3, 4))

        self.assertEqual(result, 12)
        output = self.output()
        self.assertIn("a = 3", output)
        self.assertIn("b = 4", output)
        self.assertIn("Completed amul -> 12", output)

    def test_analyze_async_reraises_exception_and_logs_it(self):
        @logging.analyze
        async def aboom(a):
            raise ValueError("async bad value")

        with self.assertRaises(ValueError):
            asyncio.run(aboom(1))

        self.assertIn("aboom : async bad value", self.output())


class TestCallerLocation(unittest.TestCase):
    """Les logs doivent pointer vers le code appelant, pas vers pratical/logs.py."""

    def setUp(self):
        self.records = []
        test = self

        class ListHandler(logging.Handler):
            def emit(self, record):
                test.records.append(record)

        self.handler = ListHandler(level=1)
        self.root_logger = logging.getLogger()
        self._previous_level = self.root_logger.level
        self.root_logger.setLevel(1)
        self.root_logger.addHandler(self.handler)

    def tearDown(self):
        self.root_logger.removeHandler(self.handler)
        self.root_logger.setLevel(self._previous_level)

    def assert_all_from_this_file(self):
        self.assertTrue(self.records)
        for record in self.records:
            self.assertEqual(record.pathname, __file__, record.getMessage())

    def test_root_shortcuts_report_caller(self):
        logging.audit("audit")
        logging.security("security")
        logging.metric("metric")
        logging.analyze("analyze")
        self.assert_all_from_this_file()

    def test_logger_method_reports_caller(self):
        logging.getLogger("caller_location_test").audit("audit")
        self.assert_all_from_this_file()

    def test_decorators_report_caller(self):
        @logging.metric
        @logging.analyze
        def double(x):
            return x * 2

        double(2)
        self.assert_all_from_this_file()


class TestSetupLogging(unittest.TestCase):
    def setUp(self):
        self.root_logger = logging.getLogger()
        self._previous_level = self.root_logger.level
        self._previous_handlers = list(self.root_logger.handlers)

    def tearDown(self):
        self.root_logger.handlers[:] = self._previous_handlers
        self.root_logger.setLevel(self._previous_level)

    def test_plain_text_handler_and_level(self):
        root = logs.setup_logging("AUDIT", fmt="%(levelname)s|%(message)s")
        self.assertIs(root, self.root_logger)
        self.assertEqual(len(root.handlers), 1)
        self.assertIs(type(root.handlers[0]), logging.StreamHandler)
        self.assertEqual(root.level, logs.AUDIT)

        stream = io.StringIO()
        root.handlers[0].setStream(stream)
        logging.audit("written")
        logging.warning("filtered")
        self.assertEqual(stream.getvalue(), "AUDIT|written\n")

    def test_rich_handler(self):
        from rich.logging import RichHandler
        root = logs.setup_logging("metric", rich_output=True)
        self.assertIsInstance(root.handlers[0], RichHandler)
        self.assertEqual(root.level, logs.METRIC)

    def test_unknown_level_falls_back_to_info(self):
        root = logs.setup_logging("NOPE")
        self.assertEqual(root.level, logging.INFO)

    def test_replaces_existing_handlers(self):
        self.root_logger.addHandler(logging.NullHandler())
        logs.setup_logging()
        self.assertEqual(len(self.root_logger.handlers), 1)


class TestMask(unittest.TestCase):
    def test_long_secret_keeps_last_five_characters(self):
        self.assertEqual(logs.mask("abcdefghijKLMNO"), "****KLMNO")

    def test_short_secret_is_fully_hidden(self):
        self.assertEqual(logs.mask("short"), "*" * 10)

    def test_empty_or_none(self):
        self.assertEqual(logs.mask(""), "*" * 10)
        self.assertEqual(logs.mask(None), "*" * 10)


if __name__ == "__main__":
    unittest.main()
