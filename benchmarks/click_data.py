"""Benchmark wiki for pallets/click. It was written from the source code alone, asked words included, before
any changelog entry was looked at, and has not been changed since: the entries are the held-out questions.
Do not tune on them. See benchmarks/changelog.py.

Each bullet is `file Symbol — role · Asked: words`."""
WIKI = {
"options": ("Options", "How options are declared and get their value.", "option, flag", """
core.py Option.__init__ — option settings: prompt, hide_input, is_flag, flag_value, multiple, count, show_default, show_envvar · Asked: on off switch; repeat an option several times; -vvv verbosity
core.py Option._parse_decls — python name from the --long and -s spellings, splits --on/--off pairs · Asked: dashes become underscores; yes no pair; name of the function argument
core.py Option.get_help_record — help row of an option: spellings, metavar, default, envvar, range · Asked: what --help prints next to an option; show the default in help
core.py Option.get_help_extra — default, envvar, range and required shown in brackets after the help text · Asked: [default: x] is shown wrong
core.py Option.get_default — default of a flag, taken from flag_value when default is True · Asked: value of a switch nobody passed
core.py Option.prompt_for_value — asks interactively for a missing option value · Asked: ask the user when the option is left out
core.py Option.resolve_envvar_value — reads the option from its environment variable or auto_envvar_prefix · Asked: set an option through the shell environment
core.py Option.value_from_envvar — converts the environment string of an option, flags and multiple included · Asked: several values in one env var; FLAG=1 turns it on
decorators.py option — attaches an Option to a command · Asked: add a --something to my command
"""),
"arguments": ("Arguments and parameters", "Shared parameter behaviour and positional arguments.", "argument, parameter", """
core.py Argument.__init__ — positional argument: required, nargs, default checks · Asked: positional value that is optional; take any number of files
core.py Argument.make_metavar — argument placeholder in usage: brackets, dots, deprecated mark · Asked: how FILENAME... is displayed
core.py Parameter.__init__ — common settings of options and arguments, nargs, multiple, callback, expose_value · Asked: run my own check on a value; hide a value from the function
core.py Parameter.consume_value — order of command line, envvar, default_map and default · Asked: which one wins, config file or environment; precedence of sources
core.py Parameter.get_default — default value, default_map first, calls it when callable · Asked: compute the default at run time
core.py Parameter.type_cast_value — converts by type, nargs and multiple · Asked: turn the text into a number; wrong number of values given
core.py Parameter.value_is_missing — decides whether a value counts as missing · Asked: empty input treated as not given
core.py Parameter.process_value — converts, checks required and runs the callback · Asked: complains that a required value is not there
core.py Parameter.handle_parse_result — consumes, processes and stores the value in ctx.params · Asked: how a value ends up in the function call
core.py Parameter.resolve_envvar_value — first non-empty of the listed environment variables · Asked: empty env var ignored
"""),
"commands": ("Commands", "Running one command.", "command", """
core.py Command.main — entry point: runs in standalone mode, catches errors, exit code, Ctrl+C, broken pipe · Asked: program quits instead of returning; what happens on ctrl-c; exit status
core.py Command.make_context — creates the context and starts parsing · Asked: where parsing of sys.argv begins
core.py Command.parse_args — parses arguments, no_args_is_help, unexpected extra arguments · Asked: show help when nothing is typed; got unexpected extra argument
core.py Command.invoke — runs the callback, deprecated warning · Asked: warn that a command is going away
core.py Command.get_short_help_str — one-line summary in the command list, shortened · Asked: description is cut off with dots
core.py Command.format_help_text — long help text, docstring, deprecated label, form feed cut · Asked: docstring shown as description
core.py Command.format_options — Options section of the help page · Asked: list of switches in the help
core.py Command.format_epilog — text at the end of the help page · Asked: footer below the help
core.py Command.get_help_option — builds the --help option and its names · Asked: -h as a short form of help
decorators.py command — turns a function into a Command, name from the function · Asked: underscore in function name; name my command
"""),
"groups": ("Groups", "Subcommands, chaining and collections.", "group, subcommand", """
core.py Group.__init__ — invoke_without_command, subcommand_metavar, chain · Asked: run the parent without a child; several commands in one line
core.py Group.add_command — registers a subcommand under a name · Asked: plug a command into another program
core.py Group.command — decorator to declare and attach a subcommand · Asked: nested commands like git
core.py Group.get_command — looks up a subcommand by name · Asked: load commands lazily; aliases for commands
core.py Group.resolve_command — finds the subcommand, no such command error, token_normalize_func · Asked: typo in the command name
core.py Group.list_commands — subcommand names in order · Asked: sort the commands in help
core.py Group.format_commands — Commands section of the help page · Asked: hidden commands; list of commands in help
core.py Group.invoke — runs the group callback, then its subcommands, chain and result callback · Asked: order in which chained commands run
core.py Group.result_callback — function that gets the return values of subcommands · Asked: pipeline of command results
core.py CommandCollection — merges several groups into one · Asked: combine two command line programs
"""),
"context": ("Context", "State of one command execution.", "context, ctx", """
core.py Context.__init__ — settings inherited from the parent: auto_envvar_prefix, default_map, color, terminal_width, obj · Asked: pass settings down to children; wider help output
core.py Context.invoke — calls another command or function and fills in defaults · Asked: call one command from another
core.py Context.forward — calls another command with the current params · Asked: reuse the same arguments for a different command
core.py Context.lookup_default — reads default_map · Asked: defaults from a config file
core.py Context.exit — exits with a code after closing · Asked: stop early with a status
core.py Context.close — runs call_on_close callbacks and resources · Asked: clean up at the end
core.py Context.command_path — full command name used in usage lines · Asked: program name in the usage line
core.py Context.get_parameter_source — tells whether a value came from command line, envvar or default · Asked: did the user type it or is it the default
globals.py get_current_context — active context without passing it · Asked: use ctx in a helper function
decorators.py make_pass_decorator — decorator that injects an object of a type from the context · Asked: share my own object between commands
"""),
"terminal-output": ("Terminal output", "Printing, colours, pager and progress.", "terminal, output, color", """
utils.py echo — prints text or bytes to stdout or stderr, strips colours when not a terminal · Asked: print that works on Windows; colors missing in a log file
termui.py style — adds ANSI colours, bold, underline · Asked: red text; make it bold
termui.py secho — echo and style in one call · Asked: print in color
termui.py echo_via_pager — shows long text in a pager · Asked: scroll through long output
_termui_impl.py _pipepager — feeds text to less or another program, quits early · Asked: pressing q in less
termui.py progressbar — creates a progress bar for an iterable or length · Asked: show how far a loop is
_termui_impl.py ProgressBar.render_progress — draws the bar, clears the line, not a terminal · Asked: bar leaves garbage on the line
_termui_impl.py ProgressBar.update — advances the bar by steps, current item · Asked: move the bar by hand
_termui_impl.py ProgressBar.format_eta — remaining time as text · Asked: time left
termui.py clear — clears the screen · Asked: wipe the terminal
_compat.py should_strip_ansi — whether escape codes are removed for a stream · Asked: colors in jupyter; force colors
"""),
"terminal-input": ("Terminal input", "Prompts, editor and key presses.", "input, prompt", """
termui.py prompt — asks for a value: default, hide_input, confirmation, type, retry on bad input · Asked: ask a question; type a password twice; keeps asking again
termui.py confirm — yes or no question, abort · Asked: are you sure
termui.py getchar — reads one key press · Asked: react to a key without enter
termui.py pause — press any key to continue · Asked: wait for the user
termui.py edit — opens text or files in the editor · Asked: write a message in vim
_termui_impl.py Editor.edit_files — runs the editor command on files · Asked: editor with a space in its path
_termui_impl.py Editor.get_editor — picks VISUAL, EDITOR or a fallback · Asked: which editor is opened
termui.py launch — opens a URL or file in the default application · Asked: open the browser
decorators.py confirmation_option — ready-made --yes · Asked: skip the question
decorators.py password_option — ready-made --password with hidden input · Asked: secret typed on the keyboard
decorators.py version_option — ready-made --version, package version detection · Asked: print which release is installed
"""),
"types": ("Parameter types", "Converting and validating values.", "type, convert, validate", """
types.py Choice.convert — matches one of a fixed set, case_sensitive · Asked: only allow certain words; upper and lower case
types.py Choice.get_metavar — how choices are shown in usage and help · Asked: list of allowed words in the help
types.py DateTime.convert — parses dates with a list of formats · Asked: date on the command line
types.py _NumberRangeBase.convert — min and max of a number, open bounds, clamp · Asked: number between 1 and 10
types.py BoolParamType.convert — text such as yes, no, on, off, 1, 0 to a boolean · Asked: true or false typed as a word
types.py File.convert — opens a file, dash for stdin, lazy, atomic · Asked: read from a pipe or a file
types.py Path.convert — checks exists, readable, writable, executable, file or directory, resolve_path · Asked: file must exist; folder not allowed; symlink
types.py Tuple.convert — fixed number of values with different types · Asked: two values of different kinds
types.py convert_type — finds the type from a python type or the default · Asked: type guessed from the default value
types.py ParamType.convert — hook to override for a custom type · Asked: my own type
utils.py _LazyFile.open — opens the file on first use · Asked: file created although nothing was written
"""),
"help-errors": ("Help layout and errors", "Formatting text and reporting mistakes.", "help, usage, error, exception", """
formatting.py HelpFormatter.write_usage — usage line and its wrapping · Asked: long usage line breaks badly
formatting.py HelpFormatter.write_dl — two-column list of names and descriptions · Asked: columns are not aligned
formatting.py HelpFormatter.write_text — wraps and indents paragraphs · Asked: indentation of help text
formatting.py wrap_text — rewraps paragraphs, keeps blocks marked with backslash b · Asked: keep my line breaks
exceptions.py UsageError.show — prints usage, hint and error to stderr · Asked: try --help for help
exceptions.py BadParameter.format_message — invalid value for a parameter · Asked: which option was wrong
exceptions.py MissingParameter.format_message — missing option or argument, possible choices · Asked: message when something required is left out
exceptions.py NoSuchOption.format_message — unknown option and suggestions · Asked: did you mean
exceptions.py FileError.format_message — could not open file · Asked: message when a file cannot be read
"""),
"completion": ("Shell completion", "Tab completion for bash, zsh, fish and PowerShell.", "completion, tab", """
shell_completion.py shell_complete — entry point: source or complete instruction · Asked: install tab completion
shell_completion.py ShellComplete.get_completions — finds what to complete for the typed words · Asked: suggestions after pressing tab
shell_completion.py ShellComplete.source — script to put in the shell profile · Asked: line for .bashrc
shell_completion.py BashComplete._check_version — requires bash 4.4 · Asked: old bash on mac
shell_completion.py ZshComplete.format_completion — zsh output with descriptions · Asked: colon in zsh suggestions
shell_completion.py FishComplete.format_completion — fish output with descriptions · Asked: help text breaks fish
shell_completion.py split_arg_string — splits an unfinished command line · Asked: open quote while completing
shell_completion.py _resolve_context — walks the typed subcommands · Asked: tab inside a nested command
shell_completion.py _is_incomplete_option — whether an option still needs a value · Asked: suggests options where a value is expected
core.py Parameter.shell_complete — completions of one parameter, custom function · Asked: my own suggestions for a value
core.py Command.shell_complete — completions of option names · Asked: hidden options are suggested
"""),
"parsing-testing": ("Parsing and testing", "Splitting the command line and running commands in tests.", "parser, test", """
core.py Command._scan_tokens — splits argv into options, values and rest · Asked: values that start with a dash; double dash; -abc as three switches
core.py Command._assign_args — distributes words over positional arguments · Asked: one argument takes the rest
testing.py CliRunner.invoke — runs a command in a test and returns a Result · Asked: unit test my command; check the exit code
testing.py CliRunner.isolation — replaces stdin, stdout, stderr and environment during a test · Asked: fake keyboard input in a test
testing.py Result.output — captured text of a test run · Asked: what the program printed
utils.py open_file — opens a path or dash as a stream · Asked: use - for standard input
utils.py get_app_dir — config folder of the application per system · Asked: where to save settings
utils.py _make_default_short_help — first sentence of the help, cut at a length · Asked: summary ends too early
"""),
}
